"""Slurm submission RPC and foreground allocation worker (standard library only)."""
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import time

TERMINAL = {'succeeded', 'failed', 'cancelled'}
MAX_JOBS_PER_NODE = 4


def root():
    return Path.home() / '.local/state/job-scheduler/slurm'


def directory(job_id):
    if not re.fullmatch(r'[0-9a-f]{32}', job_id):
        raise ValueError('Invalid job ID')
    return root() / job_id


def save(path, value):
    tmp = path.with_name(path.name + '.' + str(os.getpid()) + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False))
    tmp.replace(path)


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True,
                          timeout=kwargs.pop('timeout', 15), **kwargs)


def checked(args, **kwargs):
    r = run(args, **kwargs)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-2000:])
    return r.stdout.strip()


def seconds(value):
    days, _, clock = value.rpartition('-')
    parts = [int(x) for x in clock.split(':')]
    if len(parts) != 3 or parts[1] >= 60 or parts[2] >= 60:
        raise ValueError('Slurm time must be [days-]hours:minutes:seconds')
    result = int(days or 0) * 86400 + parts[0] * 3600 + parts[1] * 60 + parts[2]
    if result <= 60 or result > 72 * 3600:
        raise ValueError('Slurm time must be greater than 60 seconds and at most 72 hours')
    return result


def batch_command(job, path, dependencies, *, cpus_per_task=None):
    opts = job['slurm']
    if cpus_per_task is None:
        cpus_per_task = opts['cpus_per_task']
    args = ['sbatch', '--parsable', '--partition=' + opts['partition'],
            '--nodes=1', '--ntasks=1', '--cpus-per-task=' + str(cpus_per_task),
            '--time=' + opts['time'], '--job-name=js-' + job['id'],
            '--chdir=' + str(path), '--output=' + str(path / 'output.log'),
            '--error=' + str(path / 'output.log'), '--open-mode=append',
            '--signal=B:USR1@60', '--no-requeue', '--export=NONE']
    if opts['exclusive']:
        args.append('--exclusive')
    if opts.get('account'):
        args.append('--account=' + opts['account'])
    if opts.get('qos'):
        args.append('--qos=' + opts['qos'])
    if opts.get('mem'):
        args.append('--mem=' + opts['mem'])
    if opts.get('gres'):
        args.append('--gres=' + opts['gres'])
    hosts = job['allowed_hosts']
    if job.get('requested_host'):
        args.append('--nodelist=' + job['requested_host'])
    else:
        # Do not expand the user's configured execution hosts silently.
        excluded = checked(['sinfo', '-h', '-N', '-p', opts['partition'], '-o', '%N']).splitlines()
        excluded = sorted(set(excluded) - set(hosts))
        if excluded:
            args.append('--exclude=' + ','.join(excluded))
    if dependencies:
        args += ['--dependency=afterok:' + ':'.join(dependencies), '--kill-on-invalid-dep=yes']
    return args + [str(path / 'batch.sh')]


def submit(request):
    job = request['job']
    path = directory(job['id'])
    # An existing journal is never resubmitted, even after an ambiguous SSH loss.
    if (path / 'job.json').exists():
        return json.loads((path / 'job.json').read_text())
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    code = request['worker_source']
    remote = request['container_source']
    (path / 'slurm_remote.py').write_text(code)
    (path / 'container_runtime.py').write_text(remote)
    script = '#!/bin/bash\nset -euo pipefail\nexec ' + shlex.join(
        ['/usr/bin/python3', '-u', str(path / 'slurm_remote.py'), '--worker', job['id']]) + '\n'
    (path / 'batch.sh').write_text(script)
    command = batch_command(job, path, request.get('dependencies', []))
    job.update(status='dispatching', submitted=time.time())
    save(path / 'job.json', job)  # Write ahead of the possibly ambiguous sbatch call.
    try:
        result = run(command)
        if result.returncode:
            job.update(status='failed', finished=time.time(), error=result.stderr.strip()[-2000:])
        else:
            value = result.stdout.strip().split(';')[0]
            if not value.isdigit():
                raise RuntimeError('Unrecognized sbatch response; submission may have succeeded')
            job.update(slurm_id=value, status='queued')
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        job.update(status='unknown', error='Submission outcome uncertain; will not resubmit: ' + str(exc))
    save(path / 'job.json', job)
    return job


def submit_group(request):
    jobs = request['jobs']
    if not 2 <= len(jobs) <= MAX_JOBS_PER_NODE or len({j['id'] for j in jobs}) != len(jobs):
        raise ValueError(f'A shared allocation requires 2 to {MAX_JOBS_PER_NODE} different jobs')
    leader = jobs[0]['id']
    paths = [directory(j['id']) for j in jobs]
    # A previous invocation may have died partway through the journal writes.
    # Its allocation intent is durable before any sbatch can be sent.
    group_file = paths[0] / 'group.json'
    if group_file.exists():
        if set(json.loads(group_file.read_text())['members']) != {j['id'] for j in jobs}:
            return {'jobs': [submit(dict(request, job=j)) for j in jobs]}
        results = []
        for job, path in zip(jobs, paths):
            if (path / 'job.json').exists():
                results.append(json.loads((path / 'job.json').read_text()))
            else:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
                job.update(status='unknown', allocation_id=leader,
                           error='Interrupted group submission; no automatic resubmission')
                save(path / 'job.json', job)
                results.append(job)
        return {'jobs': results}
    if any((p / 'job.json').exists() for p in paths):
        # Another PC may already have submitted/cancelled one of these UUIDs.
        return {'jobs': [submit(dict(request, job=j)) for j in jobs]}
    for path in paths:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    save(group_file, {'members': [j['id'] for j in jobs]})
    for job, path in zip(jobs, paths):
        job.update(status='dispatching', allocation_id=leader,
                   allocation_members=[j['id'] for j in jobs], submitted=time.time())
        (path / 'slurm_remote.py').write_text(request['worker_source'])
        (path / 'container_runtime.py').write_text(request['container_source'])
        save(path / 'job.json', job)
    (paths[0] / 'slurm_group.py').write_text(request['group_source'])
    (paths[0] / 'batch.sh').write_text('#!/bin/bash\nset -euo pipefail\nexec ' + shlex.join(
        ['/usr/bin/python3', '-u', str(paths[0] / 'slurm_group.py'), leader]) + '\n')
    command = batch_command(jobs[0], paths[0], [],
                            cpus_per_task=sum(job['slurm']['cpus_per_task'] for job in jobs))
    # The coordinator has its own log; individual workers retain output.log.
    command = [('--output=' + str(paths[0] / 'allocation.log')) if x.startswith('--output=')
               else ('--error=' + str(paths[0] / 'allocation.log')) if x.startswith('--error=')
               else x for x in command]
    try:
        result = run(command)
        if result.returncode:
            for job in jobs:
                job.update(status='failed', finished=time.time(), error=result.stderr.strip()[-2000:])
        else:
            value = result.stdout.strip().split(';')[0]
            if not value.isdigit():
                raise RuntimeError('Unrecognized sbatch response')
            for job in jobs:
                job.update(status='queued', slurm_id=value)
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        for job in jobs:
            job.update(status='unknown', error='Group submission outcome uncertain: ' + str(exc))
    for job, path in zip(jobs, paths):
        save(path / 'job.json', job)
    return {'jobs': jobs}


def listing():
    text = checked(['squeue', '-h', '-u', str(os.getuid()), '-o', '%i|%j|%T|%N|%r'])
    return {row[1]: row for line in text.splitlines() if len(row := line.split('|', 4)) == 5}


def refresh(job, live):
    path = directory(job['id'])
    row = live.get('js-' + job.get('allocation_id', job['id']))
    if row:
        job['slurm_id'] = row[0]
        job['slurm_state'] = row[2]
        job['pending_reason'] = row[4]
        job.pop('error', None)
        if row[2] == 'PENDING':
            job['status'] = 'queued'
        else:
            job['host'] = row[3]
            job['status'] = 'cancelling' if row[2] == 'COMPLETING' else 'running'
    runtime = path / 'runtime.json'
    if runtime.exists():
        data = json.loads(runtime.read_text())
        # Completed worker results remain useful after Slurm purges its record.
        job.update(data)
    if not row and not job.get('slurm_id') and job['status'] == 'dispatching':
        job.update(status='unknown', error='Submission outcome uncertain; no automatic resubmission')
    if not row and job.get('slurm_id') and job['status'] not in TERMINAL:
        r = run(['scontrol', 'show', 'job', '-o', job['slurm_id']])
        fields = dict(re.findall(r'(\w+)=(\S+)', r.stdout))
        state = fields.get('JobState')
        if state:
            job['slurm_state'] = state
        if state == 'COMPLETED' and not job.get('cleanup_error'):
            job.update(status='succeeded', exit_code=0)
        elif state in ('CANCELLED', 'FAILED', 'TIMEOUT', 'NODE_FAIL', 'OUT_OF_MEMORY',
                       'BOOT_FAIL', 'DEADLINE', 'PREEMPTED', 'REVOKED'):
            job.update(status='cancelled' if state == 'CANCELLED' else 'failed')
            code = fields.get('ExitCode', '0:0').split(':')
            job['exit_code'] = int(code[0]) or (128 + int(code[1]) if int(code[1]) else None)
            job['error'] = 'Slurm: ' + state
        elif not state and job['status'] not in TERMINAL:
            job.update(status='unknown', error='Slurm record expired; no final worker result is available')
        if job['status'] in TERMINAL:
            job.setdefault('finished', time.time())
    return job


def sync():
    live = listing()
    jobs = []
    for file in sorted(root().glob('*/job.json')):
        job = json.loads(file.read_text())
        if job['status'] not in TERMINAL:
            job = refresh(job, live)
            save(file, job)
        jobs.append(job)
    return {'jobs': jobs}


def cancel(job_id, client_job=None):
    path = directory(job_id)
    if not (path / 'job.json').exists() and client_job is not None:
        if client_job['id'] != job_id:
            raise ValueError('Cancellation ID mismatch')
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        job = dict(client_job, status='cancelled', finished=time.time(), exit_code=None)
        # A delayed submit RPC must see this tombstone and never call sbatch.
        save(path / 'job.json', job)
        return job
    job = json.loads((path / 'job.json').read_text())
    if job['status'] in TERMINAL:
        return job
    job = refresh(job, listing())
    if job.get('allocation_members') and job['status'] not in TERMINAL:
        (path / 'cancel.request').touch()
        if not (path / 'runtime.json').exists():
            job.update(status='cancelled', finished=time.time(), exit_code=None)
        else:
            job.update(status='cancelling', cancel_requested=True)
        save(path / 'job.json', job)
        members = [directory(i) for i in job['allocation_members']]
        if all((p / 'cancel.request').exists() or
               json.loads((p / 'job.json').read_text())['status'] in TERMINAL for p in members):
            checked(['scancel', '--full', job['slurm_id']])
        return job
    if job['status'] not in TERMINAL:
        if not job.get('slurm_id'):
            raise RuntimeError('Submission outcome uncertain; identify the Slurm job before cancelling')
        checked(['scancel', '--full', job['slurm_id']])
        job.update(status='cancelling', cancel_requested=True)
        save(path / 'job.json', job)
    return job


class Interrupted(BaseException):
    pass


def worker(job_id):
    if not os.environ.get('SLURM_JOB_ID') or not os.environ.get('SLURM_JOB_NODELIST'):
        raise RuntimeError('Worker may only run inside a Slurm allocation')
    path = directory(job_id)
    job = json.loads((path / 'job.json').read_text())
    host = socket.gethostname().split('.')[0]
    if host not in job['allowed_hosts']:
        raise RuntimeError('Allocated host is outside the saved execution configuration: ' + host)
    spec = importlib.util.spec_from_file_location('container_runtime', path / 'container_runtime.py')
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.root_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    req = dict(job['execution'][host], **job['probe_settings'][host],
               id=job_id, command=job['command'], job_container='job-scheduler-slurm-' + job_id)
    data = dict(status='running', started=time.time(), host=host,
                slurm_id=os.environ['SLURM_JOB_ID'], job_container=req['job_container'])
    save(path / 'runtime.json', data)
    interrupted = []

    def stop(signum, frame):
        if not interrupted:
            interrupted.append(signum)
            raise Interrupted()

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1, signal.SIGHUP):
        signal.signal(sig, stop)
    code = 1
    template_started_here = False
    try:
        if job.get('slurm_id') and job['slurm_id'] != os.environ['SLURM_JOB_ID']:
            raise RuntimeError('Slurm allocation does not match the job record')
        if (path / 'cancel.request').exists():
            stop(signal.SIGTERM, None)
        # All Docker preparation and GPU inspection happens AFTER allocation.
        if job.get('allocation_members'):
            assigned = json.loads((path / 'assignment.json').read_text())
            if assigned['slurm_id'] != os.environ['SLURM_JOB_ID'] or assigned['host'] != host:
                raise RuntimeError('GPU assignment does not match this allocation')
            os.sched_setaffinity(0, assigned['cpus'])
            gpu = assigned['gpu']
        else:
            template_started_here = runtime.template_running(req) is not True
            print('Preparing container environment inside Slurm allocation on ' + host, flush=True)
            inv = runtime.probe(req)
            gpus = [g for g in inv['gpus'] if not g['excluded'] and g['idle']
                    and g['available_mib'] >= job['min_free_mib']]
            if not gpus:
                raise RuntimeError('No idle eligible GPU in the allocated node; direct/external jobs may still be running')
            def priority(gpu):
                return max((v for k, v in job['gpu_priorities'].items()
                            if k.casefold() in gpu['name'].casefold()), default=0)
            gpu = max(gpus, key=priority)
        req['gpu'] = gpu['uuid']
        data.update(gpu=gpu['uuid'], gpu_index=gpu['index'], gpu_name=gpu['name'])
        save(path / 'runtime.json', data)
        # A container-side timeout also bounds the lifetime if the host worker
        # is killed without running its finally block (Docker is a daemon).
        remaining = max(1, int(seconds(job['slurm']['time']) - (time.time() - data['started']) - 60))
        req['command'] = shlex.join(['timeout', '--signal=TERM', '--kill-after=10',
                                    str(remaining) + 's', 'bash', '-o', 'pipefail', '-c', job['command']])
        command = runtime.job_command(req)
        command[2:2] = ['--cpuset-cpus', ','.join(map(str, sorted(os.sched_getaffinity(0))))]
        for key in ('SLURM_JOB_ID', 'SLURM_JOB_NODELIST', 'SLURM_JOB_PARTITION', 'SLURM_CPUS_PER_TASK'):
            if key in os.environ:
                command[2:2] = ['--env', key + '=' + os.environ[key]]
        if job.get('allocation_members'):
            command[2:2] = ['--env', 'TF_FORCE_GPU_ALLOW_GROWTH=true']
        if job['slurm'].get('mem'):
            # Slurm accepts MiB by default; Docker accepts bytes by default.
            mem = job['slurm']['mem']
            command[2:2] = ['--memory', mem + ('m' if mem.isdigit() else '')]
        code = subprocess.call(command)
        data.update(status='succeeded' if code == 0 else 'failed', exit_code=code)
    except Interrupted:
        timed_out = interrupted[0] == signal.SIGUSR1
        data.update(status='failed' if timed_out else 'cancelled', exit_code=None,
                    error='Time limit approaching' if timed_out else 'Slurm termination signal')
    except Exception as exc:
        data.update(status='failed', exit_code=None, error=str(exc))
    finally:
        try:
            runtime.remove_container(req)
        except Exception as exc:
            data.update(status='unknown', cleanup_error=str(exc))
        try:
            runtime.stop_idle_template(req)
            # Interrupted first-time environment setup may leave pip/SUMO in
            # the template. A template we started in our exclusive allocation
            # must also stop before that allocation is released.
            if template_started_here and runtime.template_running(req) is True:
                result = runtime.run(['docker', 'stop', '--time', '10', req['container']])
                if result.returncode:
                    raise RuntimeError(result.stderr.strip())
        except Exception as exc:
            data['template_cleanup_error'] = str(exc)
        data['finished'] = time.time()
        save(path / 'runtime.json', data)
    return code


def main(req):
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root() / 'rpc.lock').open('a') as lock:
        deadline = time.monotonic() + 10
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise RuntimeError('Slurm submission queue is busy; retry later')
                time.sleep(.05)
        action = req['action']
        if action == 'submit':
            return submit(req)
        if action == 'submit_group':
            return submit_group(req)
        if action == 'sync':
            return sync()
        if action == 'cancel':
            return cancel(req['id'], req.get('job'))
        if action == 'logs':
            file = directory(req['id']) / 'output.log'
            if not file.exists():
                return {'log': ''}
            with file.open('rb') as stream:
                stream.seek(max(0, file.stat().st_size - 256 * 1024))
                text = stream.read().decode('utf-8', errors='replace')
            return {'log': '\n'.join(text.splitlines()[-req.get('lines', 80):])}
        if action == 'nodes':
            return {'text': checked(['sinfo', '-N', '-p', req['partition'],
                                     '--nodes=' + ','.join(req['hosts']), '-o', '%N %T %c %m %G'])}
        raise ValueError('Unknown Slurm RPC action')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        sys.exit(worker(sys.argv[2]))
    try:
        print(json.dumps(main(json.load(sys.stdin)), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
