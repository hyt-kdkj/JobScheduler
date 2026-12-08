"""Client integration for Slurm. Compute hosts are never used for new launches."""
import base64
import fcntl
from itertools import islice
import json
import re
import shlex
import subprocess
import sys
import time

from slurm_remote import MAX_JOBS_PER_NODE, seconds

OPTIONS = {'partition', 'time', 'exclusive', 'cpus_per_task', 'account', 'qos', 'mem', 'gres', 'jobs_per_node'}


def settings_for_job(cfg, overrides):
    if not isinstance(overrides, dict) or overrides.keys() - OPTIONS:
        raise ValueError('Unknown Slurm job settings')
    options = {k: v for k, v in cfg['slurm'].items() if k in OPTIONS}
    options.update(overrides)
    for key in ('partition', 'time'):
        if not isinstance(options.get(key), str) or not options[key].strip():
            raise ValueError('slurm.' + key + ' must be a nonempty string')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', options['partition']):
        raise ValueError('Invalid Slurm partition')
    if not re.fullmatch(r'(?:[0-9]+-)?[0-9]+:[0-9]{2}:[0-9]{2}', options['time']):
        raise ValueError('Slurm time must be [days-]hours:minutes:seconds')
    seconds(options['time'])
    if type(options.get('cpus_per_task')) is not int or options['cpus_per_task'] < 1:
        raise ValueError('slurm.cpus_per_task must be positive')
    if not isinstance(options.get('exclusive'), bool):
        raise ValueError('slurm.exclusive must be a boolean')
    for key in ('account', 'qos', 'gres'):
        if key in options and (not isinstance(options[key], str) or
                               not re.fullmatch(r'[A-Za-z0-9_:.,/-]+', options[key])):
            raise ValueError('Invalid slurm.' + key)
    if 'mem' in options and (not isinstance(options['mem'], str) or
                             not re.fullmatch(r'[1-9][0-9]*[KMGTP]?', options['mem'])):
        raise ValueError('slurm.mem must be a positive size such as 8192 or 8G')
    if not options['exclusive']:
        raise ValueError('This backend requires exclusive nodes; GPU sharing needs site GRES integration')
    jobs_per_node = options.get('jobs_per_node', 1)
    if type(jobs_per_node) is not int or not 1 <= jobs_per_node <= MAX_JOBS_PER_NODE:
        raise ValueError(f'slurm.jobs_per_node must be an integer from 1 to {MAX_JOBS_PER_NODE}')
    return options


def validate(cfg):
    if not isinstance(cfg.get('slurm'), dict) or cfg['slurm'].keys() - (OPTIONS | {'submit_host'}):
        raise ValueError('Invalid slurm configuration')
    host = cfg['slurm'].get('submit_host')
    if not isinstance(host, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', host):
        raise ValueError('slurm.submit_host must be an SSH alias')
    settings_for_job(cfg, {})


def rpc(cfg, request):
    import scheduler as s
    host = cfg['slurm']['submit_host']
    source = (s.HERE / 'slurm_remote.py').read_text()
    encoded = base64.b64encode(source.encode()).decode()
    loader = 'import base64;exec(compile(base64.b64decode(' + repr(encoded) + '),"<slurm-rpc>","exec"))'
    with s.ssh_connection_slot(host, timeout=2):
        if s.SSH_GATEWAY is not None and host == s.SSH_GATEWAY.host:
            s.SSH_GATEWAY.proxy_option(lock_timeout=2)
            command = ['ssh', '-x', '-T', '-S', str(s.SSH_GATEWAY.socket),
                       '-o', 'ControlMaster=no', '-o', 'ProxyCommand=/bin/false', host]
        else:
            command = s.ssh_command(read_only=request['action'] != 'submit') + [host]
        try:
            r = subprocess.run(command + [shlex.join(['python3', '-c', loader])],
                               input=json.dumps(request), capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f'{host}: Slurm {request["action"]} failed: {type(exc).__name__}') from exc
        if r.returncode:
            error = r.stderr.strip()[-2000:]
            if s.SSH_GATEWAY is not None:
                s.SSH_GATEWAY.check_failure(error)
            raise RuntimeError(error or 'Slurm SSH failed')
    try:
        data = json.loads(r.stdout)
    except ValueError as exc:
        raise RuntimeError('Invalid Slurm RPC output: ' + r.stdout[-500:]) from exc
    if 'error' in data and 'status' not in data:
        raise RuntimeError(data['error'])
    return data


def sync(cfg, queue):
    records = rpc(cfg, {'action': 'sync'})['jobs']
    known = {j['id'] for j in records}
    for job in queue.all():
        if (job.get('backend') == 'slurm' and job['id'] not in known
                and job['status'] == 'dispatching' and job.get('connection_error')):
            # The RPC never reached the shared journal. Retrying the same UUID
            # is safe even if an earlier SSH process is still finishing.
            job['status'] = 'queued'
            queue.put(job)
    for remote in records:
        try:
            current = queue.get(remote['id'])
        except ValueError:
            current = {}
        current.update(remote)
        current.pop('connection_error', None)
        queue.put(current)


def refresh(cfg, queue):
    import scheduler as s
    sync(cfg, queue)
    # Old jobs remain readable/cancellable but can never be relaunched here.
    for job in queue.all():
        if job.get('backend') != 'slurm' and job.get('host') and job['status'] not in s.TERMINAL:
            s.refresh_status(queue, job['id'])


def prepare(cfg, job):
    import scheduler as s
    execution = s.job_configuration(cfg, job)
    job['allowed_hosts'] = [h['ssh'] for h in execution['hosts']]
    job['probe_settings'] = {h: {k: v for k, v in s.host_request(execution, h).items()
                                if k not in s.ENVIRONMENT_KEYS} for h in job['allowed_hosts']}
    if not job['allowed_hosts'] or (job.get('requested_host') and
                                    job['requested_host'] not in job['allowed_hosts']):
        raise ValueError('No configured hosts match the saved execution environment')
    job['gpu_priorities'] = cfg['priorities']


def group_key(cfg, job, referenced):
    import scheduler as s
    options = job.get('slurm', {})
    size = options.get('jobs_per_node', 1)
    if (job.get('backend') != 'slurm' or job['status'] != 'queued' or job.get('slurm_id')
            or job.get('depends_on') or job['id'] in referenced
            or size == 1 or 'mem' in options or 'gres' in options):
        return None
    requested = job.get('requested_host')
    hosts = [host for host in s.job_configuration(cfg, job)['hosts']
             if not requested or host['ssh'] == requested]
    host_limit = cfg.get('max_jobs_per_host')
    if not hosts or (host_limit is not None and host_limit < size):
        return None
    for host in hosts:
        limit = host.get('max_jobs_per_host', host_limit)
        if limit is not None and limit < size:
            return None
    return json.dumps([options, job.get('project'), requested, sorted(h['ssh'] for h in hosts),
                       job.get('execution')], sort_keys=True)


def dispatch(cfg, queue):
    import scheduler as s
    with (queue.directory / 'dispatch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sync(cfg, queue)
        while True:
            changed = False
            by_id = {j['id']: j for j in queue.all()}
            referenced = {d for j in by_id.values() for d in j.get('depends_on', [])}
            handled = set()
            for job in by_id.values():
                if job['id'] in handled:
                    continue
                if job.get('backend') != 'slurm' or job['status'] != 'queued' or job.get('slurm_id'):
                    continue
                deps = [by_id.get(i) for i in job.get('depends_on', [])]
                if any(d is None or d['status'] in ('failed', 'cancelled') for d in deps):
                    job.update(status='cancelled', finished=time.time(), error='Dependency failed/cancelled/missing')
                    queue.put(rpc(cfg, {'action': 'cancel', 'id': job['id'], 'job': job}))
                    changed = True
                    continue
                if any(d['status'] != 'succeeded' and not d.get('slurm_id') for d in deps):
                    continue
                dependencies = [d['slurm_id'] for d in deps if d['status'] != 'succeeded']
                if any(d.get('allocation_members') and d['status'] != 'succeeded' for d in deps):
                    raise ValueError('Wait for the shared-allocation dependency to finish before submitting dependent jobs')
                key = group_key(cfg, job, referenced)
                jobs = [job]
                if key is not None:
                    peers = (other for other in by_id.values()
                             if other['id'] != job['id'] and other['id'] not in handled
                             and group_key(cfg, other, referenced) == key)
                    jobs.extend(islice(peers, job['slurm']['jobs_per_node'] - 1))
                if len(jobs) > 1:
                    for item in jobs:
                        prepare(cfg, item)
                        item['status'] = 'dispatching'
                        handled.add(item['id'])
                    queue.put_many(jobs)
                    try:
                        results = rpc(cfg, dict(action='submit_group', jobs=jobs,
                            worker_source=(s.HERE / 'slurm_remote.py').read_text(),
                            group_source=(s.HERE / 'slurm_group.py').read_text(),
                            container_source=(s.HERE / 'remote.py').read_text()))['jobs']
                    except RuntimeError as exc:
                        for item in jobs:
                            item['connection_error'] = str(exc)
                        queue.put_many(jobs)
                        raise
                    queue.put_many(results)
                    for result in results:
                        print(f'{result["id"][:8]} {result["status"]} Slurm {result.get("slurm_id", "-")} (shared allocation)', flush=True)
                    changed = True
                    continue
                prepare(cfg, job)
                # Persist before the RPC; retrying this SAME id is idempotent.
                job['status'] = 'dispatching'
                queue.put(job)
                try:
                    result = rpc(cfg, dict(action='submit', job=job, dependencies=dependencies,
                                 worker_source=(s.HERE / 'slurm_remote.py').read_text(),
                                 container_source=(s.HERE / 'remote.py').read_text()))
                except RuntimeError as exc:
                    job['connection_error'] = str(exc)
                    queue.put(job)
                    raise
                queue.put(result)
                print(f'{job["id"][:8]} {result["status"]} Slurm {result.get("slurm_id", "-")}', flush=True)
                changed = True
            if not changed:
                break


def cancel(cfg, queue, ids, batch=None, all_jobs=False):
    import scheduler as s
    if all_jobs and (ids or batch):
        raise ValueError('--all cannot be combined with job IDs or --batch')
    with (queue.directory / 'dispatch.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sync(cfg, queue)
        selected = {queue.get(i)['id'] for i in ids}
        if batch:
            batches = {j['batch_id'] for j in queue.all() if j.get('batch_id', '').startswith(batch)}
            if len(batches) != 1:
                raise ValueError('Batch ID must match exactly one batch')
            selected.update(j['id'] for j in queue.all() if j.get('batch_id') in batches)
        if all_jobs:
            selected.update(j['id'] for j in queue.all() if j['status'] not in s.TERMINAL)
        if not selected and not all_jobs:
            raise ValueError('Specify job IDs, --batch BATCH_ID, or --all')
        legacy = []
        for ident in selected:
            job = queue.get(ident)
            if job['status'] in s.TERMINAL:
                continue
            if job.get('backend') != 'slurm':
                legacy.append(ident)
            else:
                queue.put(rpc(cfg, {'action': 'cancel', 'id': ident, 'job': job}))
    if legacy:
        # The legacy function takes the same lock itself.
        s.cancel_jobs(cfg, queue, legacy)
    s.show_jobs([queue.get(i) for i in selected])


def main(args, cfg, queue):
    import scheduler as s
    if args.action == 'submit':
        if args.depends_on:
            sync(cfg, queue)
        deps = list({d['id']: d for d in (queue.get(i) for i in args.depends_on)}.values())
        job = s.new_job(cfg, dict(command=args.command, name=args.name, host=args.host,
                        min_free_gb=args.min_free_gb, project=args.project,
                        depends_on=list(dict.fromkeys(d['id'] for d in deps)),
                        depends_on_names=[d.get('name') or d['id'][:8] for d in deps]))
        queue.put(job)
        print(job['id'], flush=True)
        if not args.queue_only:
            dispatch(cfg, queue)
        s.show_jobs([queue.get(job['id'])])
    elif args.action == 'submit-batch':
        jobs = s.batch_jobs(cfg, args.file, args.project)
        print(f'Batch {jobs[0]["batch_id"]}: {len(jobs)} jobs', flush=True)
        if args.dry_run:
            s.show_jobs(jobs)
            for job in jobs:
                print(job['command'])
                print('  Slurm: ' + json.dumps(job['slurm']))
        else:
            queue.add_many(jobs)
            if not args.queue_only:
                dispatch(cfg, queue)
            s.show_jobs([queue.get(j['id']) for j in jobs])
    elif args.action == 'dispatch':
        dispatch(cfg, queue)
        s.show_jobs(s.status_jobs(queue.all()))
    elif args.action == 'status':
        if args.local and args.dispatch:
            raise ValueError('--local and --dispatch cannot be combined')
        if args.dispatch:
            dispatch(cfg, queue)
        elif not args.local:
            try:
                refresh(cfg, queue)
            except RuntimeError as exc:
                print('Slurm unavailable; using cached jobs: ' + str(exc), file=sys.stderr)
        s.show_jobs(s.status_jobs(queue.all(), include_all=args.all), include_cancelled=args.all)
    elif args.action == 'cancel':
        cancel(cfg, queue, args.ids, args.batch, args.all)
    elif args.action == 'gpus':
        print(rpc(cfg, {'action': 'nodes', 'partition': cfg['slurm']['partition'],
                        'hosts': [h['ssh'] for h in cfg['hosts']]})['text'])
        from gpu_inventory import inventory
        for host, data in inventory(cfg).items():
            print(host + ': ' + ('UNAVAILABLE: ' + data['error'] if 'error' in data
                                  else 'driver ' + data['driver']))
            for gpu in data.get('gpus', []):
                print(f'  GPU {gpu["index"]} {gpu["name"]}: '
                      f'{gpu["total_mib"] - gpu["used_mib"]}/{gpu["total_mib"]} MiB free, '
                      f'{gpu["utilization"]}% utilization' + (' EXCLUDED' if gpu['excluded'] else ''))
            if data.get('processes'):
                print('  compute processes: ' + str(len(data['processes'])))
        print('Read-only physical GPU inventory; allocation and VRAM checks also run before each job.')
    elif args.action == 'logs':
        if args.lines < 1 or (args.running and args.id) or (not args.running and not args.id):
            raise ValueError('Specify a job ID or --running, and positive --lines')
        sync(cfg, queue)
        jobs = ([j for j in queue.all() if j['status'] not in s.TERMINAL | {'queued'}]
                if args.running else [queue.get(args.id)])
        for job in jobs:
            if job.get('backend') == 'slurm':
                if not job.get('slurm_id') and job['status'] == 'queued':
                    raise ValueError('Job has not been submitted to Slurm yet')
                log = rpc(cfg, {'action': 'logs', 'id': job['id'], 'lines': args.lines})['log']
            elif job.get('host'):
                log = s.remote(job['host'], {'action': 'logs', 'id': job['id'], 'lines': args.lines})['log']
            else:
                continue
            s.save_log(job, log, args.output_dir)
    elif args.action == 'info':
        job = queue.get(args.id)
        job['elapsed'] = s.elapsed(job)
        print(json.dumps(job, ensure_ascii=False, indent=2))
    elif args.action == 'export':
        if args.refresh:
            refresh(cfg, queue)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.output.with_name(args.output.name + '.tmp')
        tmp.write_text(json.dumps(dict(schema_version=1, exported_at=time.time(), jobs=queue.all()),
                                  ensure_ascii=False, indent=2) + '\n')
        tmp.replace(args.output)
        print(f'Exported {len(queue.all())} jobs: {args.output}')
    elif args.action == 'recover':
        raise ValueError('Slurm manages job execution; use status, logs, or cancel. Legacy tmux recovery is disabled.')
    else:
        raise ValueError('Unsupported Slurm action')
    return 0
