#!/usr/bin/env python3
"""GPU job queue with Slurm submission and legacy history. Requires Python 3.9+ and OpenSSH."""
import argparse
import base64
import copy
from contextlib import contextmanager, ExitStack
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import json
import itertools
import math
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import time
import uuid
from ssh_gateway import GatewayTransport, GatewayUnavailable, validate_gateway

HERE = Path(__file__).resolve().parent
TERMINAL = {'succeeded', 'failed', 'cancelled'}
ENVIRONMENT_KEYS = ('container', 'workdir', 'template_start_script', 'runtime_image')
SSH_LOCK_DIRECTORY = HERE / 'state' / 'ssh-connections'
SSH_CONNECTION_LIMITS = {}
SSH_GATEWAY = None


def configure_ssh(cfg, state_dir):
    global SSH_LOCK_DIRECTORY, SSH_GATEWAY
    SSH_LOCK_DIRECTORY = state_dir / 'ssh-connections'
    SSH_CONNECTION_LIMITS.clear()
    SSH_CONNECTION_LIMITS.update({
        host['ssh']: host.get('max_ssh_connections', cfg.get('max_ssh_connections', 1))
        for host in cfg['hosts']})
    SSH_GATEWAY = GatewayTransport(cfg['ssh_gateway']) if cfg.get('ssh_gateway') else None


def ssh_command(read_only=False):
    command = ['ssh', '-x', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
               '-o', 'ControlMaster=no', '-o', 'ControlPath=none', '-o', 'ControlPersist=no',
               '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=2']
    if SSH_GATEWAY is not None:
        command += SSH_GATEWAY.proxy_option(lock_timeout=2 if read_only else 15)
    return command


@contextmanager
def ssh_connection_slot(host, timeout=None):
    """Bound SSH connections across threads and commands sharing a state dir."""
    SSH_LOCK_DIRECTORY.mkdir(parents=True, exist_ok=True, mode=0o700)
    name = hashlib.sha256(host.encode()).hexdigest()
    deadline = None if timeout is None else time.monotonic() + timeout
    with ExitStack() as stack:
        slots = [stack.enter_context((SSH_LOCK_DIRECTORY / f'{name}.{i}.lock').open('a'))
                 for i in range(SSH_CONNECTION_LIMITS.get(host, 1))]
        while True:
            for slot in slots:
                try:
                    fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    yield
                finally:
                    fcntl.flock(slot, fcntl.LOCK_UN)
                return
            if deadline is not None and time.monotonic() >= deadline:
                raise RuntimeError(f'{host}: SSH connection busy; waited {timeout:g}s')
            time.sleep(0.05)


def read_only_request(request):
    action = request.get('action')
    return (action in ('status', 'logs', 'logs_batch') or
            (action == 'shared_sync' and not request.get('jobs')) or
            (action == 'status_batch' and all(
                item.get('action') == 'status' for item in request.get('requests', []))))


def remote(host, request):
    read_only = read_only_request(request)
    timeout = (15 if read_only else
               1900 if request.get('action') in ('probe', 'launch') else 100)
    source = (HERE / 'remote.py').read_text()
    program = 'SOURCE_CODE = ' + repr(source) + '\n' + source
    encoded = base64.b64encode(program.encode()).decode()
    loader = f"import base64; exec(compile(base64.b64decode({encoded!r}), '<remote>', 'exec'))"
    try:
        with ssh_connection_slot(host, timeout=2 if read_only else None):
            cmd = ssh_command(read_only) + [host, shlex.join(['python3', '-c', loader])]
            result = subprocess.run(cmd, input=json.dumps(request), text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'{host}: {request.get("action")} timed out after {timeout}s') from exc
    except OSError as exc:
        raise RuntimeError(str(exc)) from exc
    if result.returncode:
        error = result.stderr.strip() or f'SSH exit {result.returncode}'
        if SSH_GATEWAY is not None:
            SSH_GATEWAY.check_failure(error)
        raise RuntimeError(error)
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise RuntimeError('Non-JSON SSH output: ' + result.stdout[:500]) from exc
    if 'error' in data and 'status' not in data:
        raise RuntimeError(data['error'])
    return data


def configuration(path):
    cfg = json.loads(path.read_text())
    if cfg.get('backend', 'direct') not in ('direct', 'slurm'):
        raise ValueError('backend must be direct or slurm')
    if cfg.get('backend') == 'slurm':
        from slurm_backend import validate
        validate(cfg)
    validate_gateway(cfg.get('ssh_gateway'))
    names = [h['ssh'] for h in cfg['hosts']]
    if not names or len(names) != len(set(names)):
        raise ValueError('hosts must contain unique SSH names')
    if any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', h) for h in names):
        raise ValueError('Invalid SSH alias')
    for key in ('idle_max_used_mib', 'idle_max_utilization'):
        if not math.isfinite(cfg[key]) or cfg[key] < 0:
            raise ValueError(f'{key} must be finite and nonnegative')
    shared = cfg.get('shared_queue')
    if shared and (not isinstance(shared, dict) or shared.get('host') not in names):
        raise ValueError('shared_queue.host must name a configured SSH host')
    for entry in [cfg] + cfg['hosts']:
        if 'deprioritize' in entry and not isinstance(entry['deprioritize'], bool):
            raise ValueError('deprioritize must be a boolean')
        connections = entry.get('max_ssh_connections', cfg.get('max_ssh_connections', 1))
        if not isinstance(connections, int) or isinstance(connections, bool) or connections < 1:
            raise ValueError('max_ssh_connections must be a positive integer')
        host_limit = entry.get('max_jobs_per_host', cfg.get('max_jobs_per_host'))
        if host_limit is not None and (
                not isinstance(host_limit, int) or isinstance(host_limit, bool) or host_limit < 1):
            raise ValueError('max_jobs_per_host must be a positive integer')
        excluded = entry.get('excluded_gpu_uuids', [])
        if not isinstance(excluded, list) or any(
                not isinstance(value, str) or not value.startswith('GPU-') or len(value) <= 4
                for value in excluded):
            raise ValueError('excluded_gpu_uuids must be a list of GPU UUIDs')
        excluded_names = entry.get('excluded_gpu_names', [])
        if not isinstance(excluded_names, list) or any(
                not isinstance(value, str) or not value.strip() for value in excluded_names):
            raise ValueError('excluded_gpu_names must be a list of nonempty strings')
        limit = entry.get('max_jobs_per_gpu', cfg.get('max_jobs_per_gpu', 1))
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError('max_jobs_per_gpu must be a positive integer')
        margin = entry.get('gpu_memory_headroom_mib', cfg.get('gpu_memory_headroom_mib', 0))
        if not isinstance(margin, (int, float)) or not math.isfinite(margin) or margin < 0:
            raise ValueError('gpu_memory_headroom_mib must be nonnegative')
    projects = cfg.get('projects', {})
    if not isinstance(projects, dict):
        raise ValueError('projects must be an object')
    for name, settings in projects.items():
        if not isinstance(settings, dict) or set(settings) - set(ENVIRONMENT_KEYS):
            raise ValueError('Invalid project settings: ' + name)
        if any(not isinstance(value, str) or not value.strip() for value in settings.values()):
            raise ValueError('Project settings must be nonempty strings: ' + name)
    if cfg.get('default_project') is not None and cfg['default_project'] not in projects:
        raise ValueError('Unknown default_project')
    return cfg


def project_configuration(cfg, project):
    if project is None:
        return cfg
    if not isinstance(project, str) or project not in cfg.get('projects', {}):
        raise ValueError('Unknown project: ' + str(project))
    settings = cfg['projects'][project]
    return dict(cfg, **settings, hosts=[dict(host, **settings) for host in cfg['hosts']])


def job_configuration(cfg, job):
    # Saved paths survive a later dispatch from cron or another PC/configuration.
    if 'execution' in job:
        hosts = [dict(host, **job['execution'][host['ssh']]) for host in cfg['hosts']
                 if host['ssh'] in job['execution']]
        return dict(cfg, hosts=hosts)
    return project_configuration(cfg, job.get('project'))


def host_request(cfg, host):
    entry = next(h for h in cfg['hosts'] if h['ssh'] == host)
    result = {key: entry.get(key, cfg[key]) for key in
              ('container', 'workdir', 'idle_max_used_mib', 'idle_max_utilization')}
    if entry.get('runtime_image', cfg.get('runtime_image')):
        result['runtime_image'] = entry.get('runtime_image', cfg.get('runtime_image'))
    if entry.get('template_start_script', cfg.get('template_start_script')):
        result['template_start_script'] = entry.get('template_start_script', cfg.get('template_start_script'))
    for key, default in (('max_jobs_per_gpu', 1), ('gpu_memory_headroom_mib', 0)):
        result[key] = entry.get(key, cfg.get(key, default))
    if entry.get('max_jobs_per_host', cfg.get('max_jobs_per_host')) is not None:
        result['max_jobs_per_host'] = entry.get('max_jobs_per_host', cfg.get('max_jobs_per_host'))
    result['excluded_gpu_uuids'] = list(entry.get('excluded_gpu_uuids', cfg.get('excluded_gpu_uuids', [])))
    result['excluded_gpu_names'] = list(cfg.get('excluded_gpu_names', [])) + list(entry.get('excluded_gpu_names', []))
    return result


def priority(cfg, name):
    return max((value for pattern, value in cfg['priorities'].items()
                if pattern.lower() in name.lower()), default=0)


def inventory(cfg):
    def check(entry):
        host = entry['ssh']
        try:
            data = remote(host, dict(host_request(cfg, host), action='probe'))
            for gpu in data['gpus']:
                gpu.update(host=host, priority=priority(cfg, gpu['name']))
            return host, data
        except RuntimeError as exc:
            return host, {'error': str(exc)}
    with ThreadPoolExecutor(max_workers=len(cfg['hosts'])) as pool:
        return dict(pool.map(check, cfg['hosts']))


def candidates(cfg, inv, job, host_counts=None):
    host_counts = host_counts or {}
    deprioritized = {entry['ssh'] for entry in cfg['hosts'] if entry.get('deprioritize', False)}
    limits = {entry['ssh']: entry.get('max_jobs_per_host', cfg.get('max_jobs_per_host'))
              for entry in cfg['hosts']}
    excluded = {entry['ssh']: set(entry.get('excluded_gpu_uuids', cfg.get('excluded_gpu_uuids', [])))
                for entry in cfg['hosts']}
    excluded_names = {entry['ssh']: cfg.get('excluded_gpu_names', []) + entry.get('excluded_gpu_names', [])
                      for entry in cfg['hosts']}
    options = [gpu for host, data in inv.items() for gpu in data.get('gpus', [])
               if (not job.get('requested_host') or job['requested_host'] == host)
               and (limits.get(host) is None or
                    max(host_counts.get(host, 0), data.get('host_occupied_jobs', 0)) < limits[host])
               and gpu['uuid'] not in excluded.get(host, set())
               and not any(pattern.casefold() in gpu['name'].casefold()
                           for pattern in excluded_names.get(host, []))
               and gpu.get('accepting_jobs', gpu['idle'])
               and gpu.get('available_mib', gpu['total_mib'] - gpu['used_mib']) >= job['min_free_mib']]
    # Stable order for equal GPU models; priority is configurable, not a benchmark.
    return sorted(options, key=lambda g: (g['host'] in deprioritized,
                                        -g['priority'], g['utilization'],
                                        -g['total_mib'] + g['used_mib'],
                                        g['host'], g['index']))


class Queue:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.directory = directory
        self.db = sqlite3.connect(directory / 'queue.sqlite3', timeout=20)
        self.db.execute('CREATE TABLE IF NOT EXISTS jobs '
                        '(id TEXT PRIMARY KEY, created REAL NOT NULL, body TEXT NOT NULL)')

    def put(self, job):
        self.put_many([job])

    def put_many(self, jobs):
        with self.db:
            self.db.executemany('INSERT INTO jobs VALUES (?, ?, ?) ON CONFLICT(id) '
                                'DO UPDATE SET body=excluded.body',
                                [(job['id'], job['created'], json.dumps(job, ensure_ascii=False))
                                 for job in jobs])

    def add_many(self, jobs):
        with self.db:
            self.db.executemany('INSERT INTO jobs VALUES (?, ?, ?)', [
                (j['id'], j['created'], json.dumps(j, ensure_ascii=False)) for j in jobs])

    def all(self):
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT body FROM jobs ORDER BY created, id')]

    def update_if_unchanged(self, before, after):
        with self.db:
            self.db.execute('UPDATE jobs SET body=? WHERE id=? AND body=?',
                            (json.dumps(after, ensure_ascii=False), before['id'],
                             json.dumps(before, ensure_ascii=False)))

    def get(self, prefix):
        matches = [j for j in self.all() if j['id'].startswith(prefix)]
        if len(matches) != 1:
            raise ValueError(f'Job ID must match exactly one job: {prefix}')
        return matches[0]


def apply_result(job, data):
    if 'redirect' in data:
        data = data['redirect']
    job.pop('connection_error', None)
    job.pop('error', None)
    if data['status'] == 'missing':
        job.update(status='unknown', error='Remote job record is missing; inspect manually')
        return
    for key in ('status', 'exit_code', 'started', 'finished', 'session', 'error',
                'window_id', 'job_container', 'cleanup_error', 'template_cleanup_error'):
        if key in data:
            job[key] = data[key]
    for key in ('host', 'gpu', 'gpu_index', 'gpu_name', 'cancel_requested'):
        if key in data:
            job[key] = data[key]


def requeue(job):
    job['status'] = 'queued'
    for key in ('host', 'gpu', 'gpu_index', 'gpu_name', 'session', 'connection_error', 'error'):
        job.pop(key, None)


def launch_request(cfg, job):
    req = dict(host_request(job_configuration(cfg, job), job['host']), action='launch', id=job['id'],
                command=job['command'], gpu=job['gpu'], min_free_mib=job['min_free_mib'])
    if cfg.get('shared_queue'):
        req.update(shared_queue=True, host=job['host'], client_job=job)
    return req


def shared_rpc(cfg, request):
    preferred = cfg['shared_queue']['host']
    hosts = [preferred] + [h['ssh'] for h in cfg['hosts'] if h['ssh'] != preferred]
    errors = []
    for host in hosts:
        try:
            return remote(host, request)
        except GatewayUnavailable:
            raise  # All candidate hosts share this gateway; no more connects.
        except RuntimeError as exc:
            errors.append(f'{host}: {exc}')
    raise RuntimeError('Cannot access the SAN shared queue: ' + '; '.join(errors))


def refresh_shared(cfg, queue, publish=False):
    if not cfg.get('shared_queue'):
        return
    pending = [j for j in queue.all() if j['status'] == 'queued' and not j.get('published')] if publish else []
    response = shared_rpc(cfg, {'action': 'shared_sync', 'jobs': pending})
    existing = {j['id']: j for j in queue.all()}
    updates = []
    for remote_job in response['jobs']:
        job = dict(existing.get(remote_job['id'], {}))
        if job.get('status') in TERMINAL and remote_job['status'] not in TERMINAL:
            # Another local command may have completed a cancel while the SAN
            # snapshot was in flight. Never resurrect a terminal local record.
            continue
        # Result-sync metadata is local to each PC, never shared across clients.
        sync = job.get('result_sync')
        job.update(remote_job, published=True)
        if job['status'] in TERMINAL:
            job.pop('connection_error', None)
        if sync:
            job['result_sync'] = sync
        if job != existing.get(job['id']):
            updates.append(job)
    if updates:
        queue.put_many(updates)


def reconcile(cfg, queue):
    for job in queue.all():
        if job['status'] not in ('dispatching', 'reserved', 'running', 'cancelling', 'unknown'):
            continue
        try:
            if job.get('cancel_requested'):
                apply_result(job, remote(job['host'], {
                    'action': 'cancel', 'id': job['id'],
                    'allow_missing': job['status'] == 'dispatching'}))
            elif job['status'] == 'dispatching':
                # Same job ID, host and GPU make retries safe after a lost reply.
                result = remote(job['host'], launch_request(cfg, job))
                if result.get('status') == 'busy':
                    requeue(job)
                else:
                    apply_result(job, result)
            else:
                apply_result(job, remote(job['host'], {'action': 'status', 'id': job['id']}))
        except RuntimeError as exc:
            job['connection_error'] = str(exc)
        queue.put(job)


def resolve_dependencies(cfg, queue):
    """Cancel queued jobs whose dependencies failed/cancelled; return ready IDs."""
    shared = cfg.get('shared_queue')
    while True:
        all_jobs = queue.all()
        by_id = {j['id']: j for j in all_jobs}
        changed = False
        for job in all_jobs:
            if job['status'] != 'queued' or not job.get('depends_on'):
                continue
            names = job.get('depends_on_names') or [d[:8] for d in job['depends_on']]
            for idx, dep_id in enumerate(job['depends_on']):
                dep = by_id.get(dep_id)
                if dep is None or dep['status'] in ('failed', 'cancelled'):
                    label = names[idx] if idx < len(names) else dep_id[:8]
                    state = dep['status'] if dep is not None else 'missing'
                    reason = f'Dependency {label} {state}'
                    if job.get('published') and shared:
                        try:
                            current = shared_rpc(cfg, {'action': 'shared_cancel',
                                                       'id': job['id'], 'error': reason})
                            apply_result(job, current)
                        except RuntimeError as exc:
                            job['connection_error'] = str(exc)
                            queue.put(job)
                            break
                    if job['status'] == 'queued':
                        job.update(status='cancelled', finished=time.time(),
                                   exit_code=None, error=reason)
                    elif not job.get('error'):
                        job['error'] = reason
                    queue.put(job)
                    changed = True
                    break
        if not changed:
            break
    by_id = {j['id']: j for j in queue.all()}
    return {
        j['id'] for j in by_id.values()
        if j['status'] == 'queued'
        and all(by_id.get(dep_id, {}).get('status') == 'succeeded'
                for dep_id in j.get('depends_on', []))
    }


def dispatch(cfg, queue):
    reconcile(cfg, queue)
    ready_ids = resolve_dependencies(cfg, queue)
    # Submissions can arrive after dispatch_once publishes its queue snapshot.
    # Leave those jobs queued until a later pass has published them on the SAN.
    shared = cfg.get('shared_queue')
    waiting = [job for job in queue.all() if job['status'] == 'queued'
               and job['id'] in ready_ids
               and (not shared or job.get('published'))]
    inventories = {}
    for job in waiting:
        execution_cfg = job_configuration(cfg, job)
        key = json.dumps(execution_cfg['hosts'], sort_keys=True)
        if not execution_cfg['hosts']:
            print(f'[{job["id"][:8]}] no configured hosts match the saved execution environment',
                  file=sys.stderr, flush=True)
            continue
        if key not in inventories:
            inventories[key] = inventory(execution_cfg)
            for host, data in inventories[key].items():
                if 'error' in data:
                    print(f'[{host}] unavailable: {data["error"]}', file=sys.stderr, flush=True)
        inv = inventories[key]
        host_counts = {}
        for assigned in queue.all():
            if assigned.get('host') and assigned['status'] not in TERMINAL | {'queued'}:
                host_counts[assigned['host']] = host_counts.get(assigned['host'], 0) + 1
        for gpu in candidates(execution_cfg, inv, job, host_counts):
            # Persist the target before sending anything to the server.
            job.update(status='dispatching', host=gpu['host'], gpu=gpu['uuid'],
                       gpu_name=gpu['name'], gpu_index=gpu['index'])
            queue.put(job)
            try:
                result = remote(job['host'], launch_request(cfg, job))
                if result.get('status') == 'busy':
                    requeue(job)
                    queue.put(job)
                    gpu['idle'] = False
                    gpu['accepting_jobs'] = False
                    continue
                apply_result(job, result)
            except RuntimeError as exc:
                # Keep the reservation target and retry idempotently next time.
                job['connection_error'] = str(exc)
            queue.put(job)
            # GPU reservations are shared across projects. Discard other cached
            # inventories so the next project cannot reuse a stale free slot.
            inventories.clear()
            inventories[key] = inv
            gpu['idle'] = False
            gpu['accepting_jobs'] = False
            if host_request(execution_cfg, gpu['host'])['max_jobs_per_gpu'] > 1:
                # Refresh server-side counts/budgets after each launch, including
                # jobs still preparing their image and not yet visible to NVML.
                try:
                    data = remote(gpu['host'], dict(host_request(execution_cfg, gpu['host']), action='probe'))
                    for current in data['gpus']:
                        current.update(host=gpu['host'], priority=priority(cfg, current['name']))
                    inv[gpu['host']] = data
                except RuntimeError as exc:
                    # No fresh accounting: don't reuse any stale slot on this host.
                    inv[gpu['host']] = {'error': str(exc)}
            print(f'{job["id"][:8]} {job["status"]} '
                  f'{job["host"]} GPU {gpu["index"]} {gpu["name"]}', flush=True)
            break


def dispatch_once(cfg, queue):
    if cfg.get('backend') == 'slurm':
        raise RuntimeError('Direct dispatch is disabled; use the Slurm backend')
    with (queue.directory / 'dispatch.lock').open('a') as lock:
        # Serialize local submissions; no process stays resident.
        fcntl.flock(lock, fcntl.LOCK_EX)
        refresh_shared(cfg, queue, publish=True)
        dispatch(cfg, queue)
    sync_completed(cfg, queue)


def sync_completed(cfg, queue):
    """Pull results once for newly completed jobs; retry failed transfers later."""
    settings = cfg.get('results_sync')
    if not settings:
        return
    with (queue.directory / 'results-sync.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending = [j for j in queue.all() if j['status'] in TERMINAL and j.get('host')
                   and j.get('result_sync', {}).get('status') != 'succeeded']
        if not pending:
            return
        attempted = time.time()
        source = settings['source']
        destination = Path(settings['destination']).expanduser()
        print(f'Syncing results: {source} -> {destination}', flush=True)
        try:
            destination.mkdir(parents=True, exist_ok=True)
            with ssh_connection_slot(source.split(':', 1)[0]):
                # Keep the requested -az behavior: overwrite, never --delete.
                args = ['rsync', '-az', '--timeout=60', '-e', shlex.join(ssh_command()),
                        '--', source, str(destination) + '/']
                result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE,
                                        timeout=settings.get('timeout_seconds', 1800))
            if result.returncode:
                raise RuntimeError(result.stderr.strip() or f'rsync exit {result.returncode}')
            outcome = dict(status='succeeded', completed=time.time())
            print('Results sync succeeded.', flush=True)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            outcome = dict(status='failed', error=str(exc))
            print(f'Results sync failed; will retry on the next check: {exc}',
                  file=sys.stderr, flush=True)
        outcome.update(attempted=attempted, source=source, destination=str(destination))
        for previous in pending:
            job = queue.get(previous['id'])
            job['result_sync'] = outcome.copy()
            queue.put(job)


def elapsed(job, now=None):
    if job.get('started') is None:
        return '-'
    end = job.get('finished', time.time() if now is None else now)
    seconds = max(0, int(end - job['started']))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{hours:02}:{minutes:02}:{seconds:02}'


def job_agents(job):
    try:
        tokens = shlex.split(job.get('command', ''))
    except ValueError:
        return '-'
    training = {'train_lstm.py': 'LSTM', 'train_transformer.py': 'Transformer'}
    for token in tokens:
        if Path(token).name in training:
            return training[Path(token).name]
    agents = []
    for index, token in enumerate(tokens):
        if token == '--agents':
            for agent in tokens[index + 1:]:
                if agent.startswith('-') or agent in (';', '&&', '||', '|', '>', '>>'):
                    break
                agents.append(agent)
            break
        if token.startswith('--agents='):
            agents = [token.split('=', 1)[1]]
            break
    return '+'.join(agents) or '-'


def show_jobs(jobs, include_cancelled=True):
    now = time.time()
    order = {'succeeded': 0, 'failed': 1, 'running': 2, 'reserved': 2,
             'dispatching': 2, 'cancelling': 2, 'unknown': 2, 'queued': 3,
             'cancelled': 4}
    jobs = sorted((j for j in jobs if include_cancelled or j['status'] != 'cancelled'),
                  key=lambda j: (order.get(j['status'], 2), j['created'], j['id']))
    project_width = max([16] + [len(j.get('project', '-')) for j in jobs])
    print(f'{"ID":8} {"STATE":12} {"HOST":13} {"GPU":3} {"EXIT":4} '
          f'{"ELAPSED":10} {"SYNC":9} {"SLURM":8} {"AGENTS":24} {"PROJECT":{project_width}} NAME / COMMAND')
    for j in jobs:
        print(f'{j["id"][:8]} {j["status"]:12} {(j.get("host") or "-"):13} '
              f'{str(j.get("gpu_index", "-")):3} '
              f'{str(j.get("exit_code", "-")):4} '
              f'{elapsed(j, now):10} '
              f'{j.get("result_sync", {}).get("status", "-"):9} '
              f'{j.get("slurm_id", "-"):8} '
              f'{job_agents(j):24} '
              f'{j.get("project", "-"):{project_width}} '
              f'{j.get("name") or j["command"]}')
        if j['status'] == 'queued' and j.get('depends_on'):
            labels = j.get('depends_on_names') or [d[:8] for d in j['depends_on']]
            print('  depends_on: ' + ', '.join(labels))
        if j.get('pending_reason') and j['status'] == 'queued':
            print('  Slurm pending: ' + j['pending_reason'])
        for key in ('error', 'connection_error', 'cleanup_error', 'template_cleanup_error'):
            if j.get(key):
                print(f'  {key}: {j[key]}')
        if j.get('result_sync', {}).get('error'):
            print('  sync_error: ' + j['result_sync']['error'])


def status_jobs(jobs, include_all=False, now=None):
    if include_all:
        return jobs
    cutoff = (time.time() if now is None else now) - 2 * 24 * 60 * 60
    return [j for j in jobs if j['status'] not in ('failed', 'cancelled') and
            (j['status'] not in TERMINAL or (j.get('finished') or j['created']) > cutoff)]


def new_job(cfg, spec):
    allowed = {'command', 'name', 'host', 'min_free_gb', 'project', 'depends_on', 'depends_on_names', 'slurm'}
    if set(spec) - allowed:
        raise ValueError('Unknown job fields: ' + ', '.join(sorted(set(spec) - allowed)))
    command = spec.get('command')
    if not isinstance(command, str) or not command.strip():
        raise ValueError('Command must be a nonempty string')
    if not isinstance(spec.get('name', ''), str):
        raise ValueError('Job name must be a string')
    host = spec.get('host')
    if host and host not in [h['ssh'] for h in cfg['hosts']]:
        raise ValueError('Unknown host: ' + str(host))
    memory = spec.get('min_free_gb', 2)
    if not isinstance(memory, (float, int)) or not math.isfinite(memory) or memory < 0:
        raise ValueError('min_free_gb must be finite and nonnegative')
    depends_on = spec.get('depends_on')
    if depends_on is not None:
        if (not isinstance(depends_on, list) or
                any(not isinstance(item, str) or not item.strip() for item in depends_on)):
            raise ValueError('depends_on must be a list of nonempty strings')
    depends_on_names = spec.get('depends_on_names')
    if depends_on_names is not None:
        if (not isinstance(depends_on_names, list) or
                any(not isinstance(item, str) or not item.strip() for item in depends_on_names)):
            raise ValueError('depends_on_names must be a list of nonempty strings')
    project = spec.get('project')
    if project is None:
        project = cfg.get('default_project')
    execution_cfg = project_configuration(cfg, project)
    execution = {}
    for entry in execution_cfg['hosts']:
        request = host_request(execution_cfg, entry['ssh'])
        execution[entry['ssh']] = {key: request.get(key) for key in ENVIRONMENT_KEYS}
    job = dict(id=uuid.uuid4().hex, created=time.time(), status='queued',
                command=command, name=spec.get('name', ''), requested_host=host,
                min_free_mib=math.ceil(memory * 1024), execution=execution)
    if project is not None:
        job['project'] = project
    if depends_on:
        job['depends_on'] = list(depends_on)
        if depends_on_names:
            job['depends_on_names'] = list(depends_on_names)
    if cfg.get('backend') == 'slurm':
        from slurm_backend import settings_for_job
        job.update(backend='slurm', slurm=settings_for_job(cfg, spec.get('slurm', {})))
    elif 'slurm' in spec:
        raise ValueError('slurm job settings require backend=slurm')
    return job


def _resolve_batch_dependencies(jobs):
    by_name = {}
    for job in jobs:
        name = job.get('name', '')
        if name:
            by_name.setdefault(name, []).append(job)
    for job in jobs:
        raw = job.get('depends_on')
        if not raw:
            continue
        dep_ids, dep_names, seen = [], [], set()
        for dep_name in raw:
            matches = by_name.get(dep_name, [])
            if not matches:
                raise ValueError(f'Unknown dependency in batch: {dep_name}')
            if len(matches) > 1:
                raise ValueError(f'Ambiguous dependency name in batch: {dep_name}')
            target = matches[0]
            if target['id'] == job['id']:
                raise ValueError(f'Job cannot depend on itself: {dep_name}')
            if target['id'] not in seen:
                seen.add(target['id'])
                dep_ids.append(target['id'])
                dep_names.append(dep_name)
        job['depends_on'] = dep_ids
        job['depends_on_names'] = dep_names
    by_id = {j['id']: j for j in jobs}
    state = {}  # 0=unvisited, 1=visiting, 2=done

    def visit(job_id):
        mark = state.get(job_id, 0)
        if mark == 1:
            raise ValueError('Cyclic job dependencies detected in batch')
        if mark == 2:
            return
        state[job_id] = 1
        for dep_id in by_id[job_id].get('depends_on', []):
            visit(dep_id)
        state[job_id] = 2

    for job in jobs:
        visit(job['id'])


def batch_jobs(cfg, path, project=None):
    data = json.loads(path.read_text())
    defaults = data.get('defaults', {}) if isinstance(data, dict) else {}
    specs = data.get('jobs') if isinstance(data, dict) else data
    if not isinstance(defaults, dict) or not isinstance(specs, list) or not specs:
        raise ValueError('Batch requires a nonempty jobs list and optional defaults object')
    parameters = data.get('parameters', {}) if isinstance(data, dict) else {}
    if not isinstance(parameters, dict) or any(
            not isinstance(key, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) or
            not isinstance(values, list) or not values or any(
                not isinstance(v, (str, int, float, bool)) or
                (isinstance(v, float) and not math.isfinite(v)) for v in values)
            for key, values in parameters.items()):
        raise ValueError('parameters must map variable names to nonempty scalar lists')
    jobs, batch_id = [], uuid.uuid4().hex
    for row in specs:
        if not isinstance(row, dict):
            raise ValueError('Each batch job must be an object')
        spec = dict(defaults, **row)
        if project is not None:
            spec['project'] = project
        matrix = spec.pop('matrix', {})
        if not isinstance(matrix, dict) or any(
                not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key) or
                not isinstance(values, list) or not values or any(
                    not isinstance(v, (str, int, float, bool)) or
                    (isinstance(v, float) and not math.isfinite(v)) for v in values)
                for key, values in matrix.items()):
            raise ValueError('matrix must map variable names to nonempty scalar lists')
        if parameters.keys() & matrix.keys():
            raise ValueError('parameters and matrix must use different variable names')
        count = math.prod(len(values) for values in matrix.values())
        if len(jobs) + count > 10000:
            raise ValueError('A batch may contain at most 10000 jobs')
        for values in itertools.product(*matrix.values()):
            expanded = dict(spec)
            for field in ('command', 'name'):
                text = expanded.get(field, '')
                if isinstance(text, str):
                    for key, items in parameters.items():
                        replacement = (shlex.join([str(item) for item in items])
                                       if field == 'command' else ' '.join(map(str, items)))
                        text = text.replace('{' + key + '}', replacement)
                    # Preserve unrelated braces used by shell/Python commands.
                    for key, value in zip(matrix, values):
                        text = text.replace('{' + key + '}', str(value))
                    expanded[field] = text
            if 'depends_on' in expanded and expanded['depends_on'] is not None:
                raw_deps = expanded['depends_on']
                if not isinstance(raw_deps, list) or any(
                        not isinstance(item, str) or not item.strip() for item in raw_deps):
                    raise ValueError('depends_on must be a list of nonempty strings')
                expanded_deps = []
                for dep_text in raw_deps:
                    for key, items in parameters.items():
                        dep_text = dep_text.replace('{' + key + '}', ' '.join(map(str, items)))
                    for key, value in zip(matrix, values):
                        dep_text = dep_text.replace('{' + key + '}', str(value))
                    expanded_deps.append(dep_text)
                expanded['depends_on'] = expanded_deps
            job = new_job(cfg, expanded)
            job.update(batch_id=batch_id, batch_file=str(path.resolve()))
            jobs.append(job)
    _resolve_batch_dependencies(jobs)
    return jobs


def cancel_jobs(cfg, queue, prefixes, batch=None, all_jobs=False):
    if all_jobs and (prefixes or batch):
        raise ValueError('--all cannot be combined with job IDs or --batch')
    # Share the dispatch lock so a locally queued job cannot launch during cancel.
    with (queue.directory / 'dispatch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if all_jobs:
            # Include jobs submitted from another PC before selecting the set.
            refresh_shared(cfg, queue)
        selected = {queue.get(prefix)['id'] for prefix in prefixes}
        if all_jobs:
            selected.update(j['id'] for j in queue.all() if j['status'] not in TERMINAL)
        if batch:
            matches = {j['batch_id'] for j in queue.all()
                       if j.get('batch_id', '').startswith(batch)}
            if len(matches) != 1:
                raise ValueError('Batch ID must match exactly one batch')
            selected.update(j['id'] for j in queue.all() if j.get('batch_id') in matches)
        if not selected:
            if all_jobs:
                print('No jobs to cancel.')
                return
            raise ValueError('Specify job IDs, --batch BATCH_ID, or --all')
        for job_id in selected:
            job = queue.get(job_id)
            if job.get('published') and cfg.get('shared_queue'):
                current = shared_rpc(cfg, {'action': 'shared_cancel', 'id': job_id})
                apply_result(job, current)
            if job['status'] in TERMINAL:
                queue.put(job)
                continue
            if job['status'] == 'queued':
                job.update(status='cancelled', finished=time.time(), exit_code=None)
            else:
                # Persist intent before SSH; a lost reply can be retried by status.
                job['cancel_requested'] = True
                queue.put(job)
                try:
                    apply_result(job, remote(job['host'], {
                        'action': 'cancel', 'id': job_id,
                        'allow_missing': job['status'] == 'dispatching'}))
                except RuntimeError as exc:
                    job['connection_error'] = str(exc)
            queue.put(job)
    # Cancelling is asynchronous. A subsequent status confirms termination/sync.
    show_jobs([j for j in queue.all() if j['id'] in selected])


def log_filename(job):
    name = re.sub(r'[^\w.-]+', '_', job.get('name') or 'job')
    name = name.encode('utf-8')[:160].decode('utf-8', errors='ignore').strip('._-') or 'job'
    return f'{name}_{job["id"][:8]}.log'


def save_log(job, log, output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / log_filename(job)
    path.write_text(log + '\n', encoding='utf-8')
    print(f'Saved: {path}')


def running_logs(cfg, queue, lines, output_dir=Path('logs/current')):
    selected = [j for j in queue.all() if j.get('host') and
                j['status'] in ('dispatching', 'reserved', 'running', 'cancelling', 'unknown')]
    if not selected:
        sync_completed(cfg, queue)
        print('No running jobs.')
        return
    grouped = {}
    for job in selected:
        grouped.setdefault(job['host'], []).append(job)
    for host, jobs in grouped.items():
        try:
            result = remote(host, dict(action='logs_batch', ids=[j['id'] for j in jobs], lines=lines))
        except RuntimeError as exc:
            print(f'[{host}] logs unavailable: {exc}', file=sys.stderr)
            continue
        records = {j['id']: j for j in result['jobs']}
        for job in jobs:
            record = records[job['id']]
            updated = copy.deepcopy(job)
            if not (record['status'] == 'missing' and job['status'] == 'dispatching'):
                apply_result(updated, record)
                queue.update_if_unchanged(job, updated)
            save_log(job, record['log'], output_dir)
    sync_completed(cfg, queue)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', type=Path, default=HERE / 'hosts.json')
    p.add_argument('--state-dir', type=Path, default=HERE / 'state')
    sub = p.add_subparsers(dest='action', required=True)
    s = sub.add_parser('gpus', help='Inspect GPUs; makes no job submissions')
    s.add_argument('--project', help='Project environment to inspect')
    s = sub.add_parser('submit', help='Add one shell command to the local queue')
    s.add_argument('command', help='Quote the entire shell command')
    s.add_argument('--name', default='')
    s.add_argument('--project', help='Project environment for this job')
    s.add_argument('--host', help='Restrict to one configured SSH host')
    s.add_argument('--min-free-gb', type=float, default=2,
                   help='Minimum free VRAM in GiB (default: 2)')
    s.add_argument('--depends-on', nargs='+', default=[],
                   help='Job IDs or prefixes that must succeed before this job starts')
    s.add_argument('--queue-only', action='store_true', help='Store locally without SSH')
    s = sub.add_parser('submit-batch', help='Submit a JSON job list or parameter matrix')
    s.add_argument('file', type=Path)
    s.add_argument('--project', help='Override the project for every job in the batch')
    s.add_argument('--queue-only', action='store_true')
    s.add_argument('--dry-run', action='store_true', help='Preview without submitting or SSH')
    s = sub.add_parser('cancel', help='Cancel queued jobs or stop assigned jobs')
    s.add_argument('ids', nargs='*')
    s.add_argument('--batch', help='Cancel all jobs in this batch')
    s.add_argument('--all', action='store_true',
                   help='Cancel all unfinished jobs, including the shared queue')
    sub.add_parser('dispatch', help='Try queued jobs once, then disconnect')
    s = sub.add_parser('status', help='Show completion state and exit codes')
    s.add_argument('--local', action='store_true', help='Show cached state without SSH')
    s.add_argument('--dispatch', action='store_true', help='Also try queued jobs once')
    s.add_argument('--all', action='store_true', help='Include older history, failed and cancelled jobs')
    s = sub.add_parser('logs', help='Save the remote log tail to files, including after completion')
    s.add_argument('id', nargs='?')
    s.add_argument('--running', action='store_true', help='Get logs for all active jobs')
    s.add_argument('--output-dir', type=Path, default=Path('logs/current'),
                   help='Directory for log files (default: logs/current)')
    s.add_argument('--lines', type=int, default=80)
    s = sub.add_parser('info', help='Show saved command, session and results without SSH')
    s.add_argument('id')
    s = sub.add_parser('recover', help='Restore monitoring of an existing job container without restarting it')
    s.add_argument('ids', nargs='+', help='Job IDs or unique prefixes')
    s = sub.add_parser('export', help='Export job history as a Git-friendly JSON snapshot')
    s.add_argument('--output', type=Path, default=HERE / 'jobs/history.json')
    s.add_argument('--refresh', action='store_true', help='Fetch shared/remote state first')
    return p


def main():
    args = parser().parse_args()
    cfg = configuration(args.config)
    configure_ssh(cfg, args.state_dir)
    queue = Queue(args.state_dir)
    if cfg.get('backend') == 'slurm':
        from slurm_backend import main as slurm_main
        return slurm_main(args, cfg, queue)
    if args.action == 'submit':
        dep_ids, dep_names = [], []
        if args.depends_on:
            try:
                deps = [queue.get(prefix) for prefix in args.depends_on]
            except ValueError:
                refresh_shared(cfg, queue)
                deps = [queue.get(prefix) for prefix in args.depends_on]
            seen = set()
            for dep in deps:
                if dep['id'] not in seen:
                    seen.add(dep['id'])
                    dep_ids.append(dep['id'])
                    dep_names.append(dep.get('name') or dep['id'][:8])
        spec = dict(command=args.command, name=args.name,
                    host=args.host, min_free_gb=args.min_free_gb, project=args.project)
        if dep_ids:
            spec.update(depends_on=dep_ids, depends_on_names=dep_names)
        job = new_job(cfg, spec)
        queue.put(job)
        print(job['id'], flush=True)
        if not args.queue_only:
            dispatch_once(cfg, queue)
            show_jobs([queue.get(job['id'])])
    elif args.action == 'submit-batch':
        jobs = batch_jobs(cfg, args.file, args.project)
        print(f'Batch {jobs[0]["batch_id"]}: {len(jobs)} jobs', flush=True)
        if args.dry_run:
            show_jobs(jobs)
            for job in jobs:
                print(job['command'])
        else:
            queue.add_many(jobs)
            if not args.queue_only:
                dispatch_once(cfg, queue)
            ids = {j['id'] for j in jobs}
            show_jobs([j for j in queue.all() if j['id'] in ids])
    elif args.action == 'cancel':
        if not args.all:
            try:
                for prefix in args.ids:
                    queue.get(prefix)
                if args.batch and not any(j.get('batch_id', '').startswith(args.batch) for j in queue.all()):
                    raise ValueError('Unknown batch')
            except ValueError:
                refresh_shared(cfg, queue)
        cancel_jobs(cfg, queue, args.ids, args.batch, all_jobs=args.all)
    elif args.action == 'gpus':
        for host, data in inventory(project_configuration(
                cfg, args.project or cfg.get('default_project'))).items():
            print(host + (' priority=last' if next(h for h in cfg['hosts'] if h['ssh'] == host).get('deprioritize') else '')
                  + (f' jobs={data["host_occupied_jobs"]}/{data["host_max_jobs"]}'
                          if data.get('host_max_jobs') is not None else ''))
            if 'error' in data:
                print('  UNAVAILABLE: ' + data['error'])
            if not data.get('gpus') and 'error' not in data:
                print('  No GPUs visible')
            for g in data.get('gpus', []):
                print(f'  GPU {g["index"]} {g["name"]}: '
                      f'{g["total_mib"] - g["used_mib"]}/{g["total_mib"]} MiB free, '
                      f'{g["utilization"]}% util, priority={g["priority"]}, '
                      f'{"EXCLUDED" if g.get("excluded") else "AVAILABLE" if g.get("accepting_jobs", g["idle"]) else "FULL"}, '
                      f'slots={g.get("occupied_slots", 0)}/{g.get("max_jobs", 1)}, '
                      f'budget={g.get("available_mib", g["total_mib"] - g["used_mib"])} MiB'
                      + (f' job={g["reserved_by"][:8]}' if g['reserved_by'] else ''))
    elif args.action == 'dispatch':
        dispatch_once(cfg, queue)
        show_jobs(queue.all())
    elif args.action == 'status':
        if args.local and args.dispatch:
            raise ValueError('--local and --dispatch cannot be combined')
        if args.dispatch:
            dispatch_once(cfg, queue)
        elif not args.local:
            # Status never starts a job unless --dispatch is explicit.
            try:
                refresh_shared(cfg, queue)
            except RuntimeError as exc:
                print(f'Shared queue unavailable; using cached jobs: {exc}', file=sys.stderr)
            refresh_status(queue)
            sync_completed(cfg, queue)
        jobs = status_jobs(queue.all(), include_all=args.all)
        show_jobs(jobs, include_cancelled=args.all)
    elif args.action == 'logs':
        if args.lines < 1:
            raise ValueError('--lines must be positive')
        if args.running:
            if args.id:
                raise ValueError('Specify either a job ID or --running')
            refresh_shared(cfg, queue)
            running_logs(cfg, queue, args.lines, args.output_dir)
        else:
            if not args.id:
                raise ValueError('Specify a job ID, or use --running')
            j = queue.get(args.id)
            if not j.get('host'):
                raise ValueError('Job has not been assigned to a host yet')
            refresh_status(queue, j['id'])
            sync_completed(cfg, queue)
            log = remote(j['host'], {'action': 'logs', 'id': j['id'], 'lines': args.lines})['log']
            save_log(j, log, args.output_dir)
    elif args.action == 'recover':
        selected = []
        for prefix in args.ids:
            job = queue.get(prefix)
            if not job.get('host'):
                raise ValueError('Job has not been assigned to a host yet')
            before = copy.deepcopy(job)
            try:
                apply_result(job, remote(job['host'], dict(action='recover', id=job['id'])))
            except RuntimeError as exc:
                job['connection_error'] = str(exc)
            queue.update_if_unchanged(before, job)
            selected.append(job)
        show_jobs(selected)
    elif args.action == 'info':
        j = queue.get(args.id)
        j['elapsed'] = elapsed(j)
        if j.get('started') is not None:
            j['elapsed_seconds'] = max(0, int(j.get('finished', time.time()) - j['started']))
        print(json.dumps(j, ensure_ascii=False, indent=2))
    elif args.action == 'export':
        if args.refresh:
            refresh_shared(cfg, queue)
            refresh_status(queue)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        snapshot = dict(schema_version=1, exported_at=time.time(), jobs=queue.all())
        temporary = args.output.with_name(args.output.name + '.tmp-' + uuid.uuid4().hex)
        temporary.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + '\n')
        temporary.replace(args.output)
        print(f'Exported {len(snapshot["jobs"])} jobs: {args.output}')
    return 0


def refresh_status(queue, only=None):
    hosts = {}
    for job in queue.all():
        if (only and job['id'] != only) or job['status'] in TERMINAL or not job.get('host'):
            continue
        hosts.setdefault(job['host'], []).append(job)

    def check_host(item):
        host, jobs = item
        requests = [dict(action='cancel' if job.get('cancel_requested') else 'status',
                         id=job['id'], allow_missing=job['status'] == 'dispatching')
                    for job in jobs]
        try:
            if len(requests) == 1:
                results = [remote(host, requests[0])]
            else:
                results = remote(host, {'action': 'status_batch', 'requests': requests})['jobs']
        except RuntimeError as exc:
            results = [{'error': str(exc)} for job in jobs]
        return jobs, results

    if not hosts:
        return
    with ThreadPoolExecutor(max_workers=min(16, len(hosts))) as pool:
        for jobs, results in pool.map(check_host, hosts.items()):
            for job, data in zip(jobs, results):
                before = copy.deepcopy(job)
                if 'error' in data and 'status' not in data:
                    job['connection_error'] = data['error']
                else:
                    # A lost launch reply may precede creation of the remote record.
                    if data['status'] == 'missing' and job['status'] == 'dispatching':
                        continue
                    apply_result(job, data)
                # Only the main thread uses SQLite; preserve concurrent updates.
                queue.update_if_unchanged(before, job)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except (ValueError, RuntimeError, OSError, KeyError) as exc:
        print('error: ' + str(exc), file=sys.stderr)
        sys.exit(2)
