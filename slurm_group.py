"""Run two independent container jobs inside ONE exclusive Slurm allocation."""
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import time

import slurm_remote as r


def assignments(jobs, gpus):
    """Prefer separate idle GPUs, then share subject to slots and VRAM budget."""
    counts, budgets, result = {}, {}, {}
    limit = min([2] + [job['probe_settings'][job['_allocated_host']].get('max_jobs_per_gpu', 1)
                       for job in jobs])
    for gpu in gpus:
        counts[gpu['uuid']] = 0
        budgets[gpu['uuid']] = gpu['available_mib']
    # Assign the largest requirement first so a smaller task cannot crowd it out.
    for job in sorted(jobs, key=lambda j: j['min_free_mib'], reverse=True):
        eligible = [g for g in gpus if not g['excluded'] and g['idle']
                    and counts[g['uuid']] < limit
                    and budgets[g['uuid']] >= job['min_free_mib']]
        if not eligible:
            raise RuntimeError('Insufficient idle GPU slots/VRAM for both jobs in this allocation')
        def rank(gpu):
            priority = max((v for k, v in job['gpu_priorities'].items()
                            if k.casefold() in gpu['name'].casefold()), default=0)
            return (-counts[gpu['uuid']], priority, budgets[gpu['uuid']])
        gpu = max(eligible, key=rank)
        result[job['id']] = gpu
        counts[gpu['uuid']] += 1
        budgets[gpu['uuid']] -= job['min_free_mib']
    return result


class Stopped(BaseException):
    pass


def main(leader):
    if not os.environ.get('SLURM_JOB_ID') or not os.environ.get('SLURM_JOB_NODELIST'):
        raise RuntimeError('Group coordinator requires a Slurm allocation')
    path = r.directory(leader)
    ids = json.loads((path / 'group.json').read_text())['members']
    if len(ids) != 2 or len(set(ids)) != 2:
        raise RuntimeError('Invalid shared allocation member list')
    jobs = [json.loads((r.directory(i) / 'job.json').read_text()) for i in ids]
    host = socket.gethostname().split('.')[0]
    children, logs, signalled = {}, [], set()
    stopped = []
    runtime, req = None, None
    started_template = False
    error = None

    def stop(sig, frame):
        if not stopped:
            stopped.append(sig)
            raise Stopped()

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGUSR1, signal.SIGHUP):
        signal.signal(sig, stop)
    try:
        if any(host not in job['allowed_hosts'] for job in jobs):
            raise RuntimeError('Allocation is outside saved execution hosts')
        for job in jobs:
            job['_allocated_host'] = host
        spec = importlib.util.spec_from_file_location('container_runtime', path / 'container_runtime.py')
        runtime = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runtime)
        runtime.root_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
        req = dict(jobs[0]['execution'][host], **jobs[0]['probe_settings'][host], id=leader)
        started_template = runtime.template_running(req) is not True
        print('Preparing two-job allocation on ' + host, flush=True)
        inv = runtime.probe(req)
        active = [j for j in jobs if not (r.directory(j['id']) / 'cancel.request').exists()]
        plan = assignments(active, inv['gpus'])
        cpus = sorted(os.sched_getaffinity(0))
        if len(cpus) < max(2, sum(j['slurm']['cpus_per_task'] for j in active)):
            raise RuntimeError('Allocation must expose at least two CPUs')
        for index, job in enumerate(active):
            job_path = r.directory(job['id'])
            r.save(job_path / 'assignment.json', dict(slurm_id=os.environ['SLURM_JOB_ID'],
                   host=host, gpu=plan[job['id']], cpus=cpus[index::len(active)]))
            log = (job_path / 'output.log').open('ab', buffering=0)
            logs.append(log)
            children[job['id']] = subprocess.Popen(
                ['/usr/bin/python3', '-u', str(job_path / 'slurm_remote.py'), '--worker', job['id']],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        while any(p.poll() is None for p in children.values()):
            for job_id, process in children.items():
                if (process.poll() is None and job_id not in signalled
                        and (r.directory(job_id) / 'cancel.request').exists()):
                    process.send_signal(signal.SIGTERM)
                    signalled.add(job_id)
            time.sleep(.2)
    except Stopped:
        error = 'Slurm allocation time limit' if stopped[0] == signal.SIGUSR1 else 'Slurm allocation cancelled'
    except Exception as exc:
        error = str(exc)
    finally:
        for process in children.values():
            if process.poll() is None:
                process.send_signal(signal.SIGUSR1 if stopped and stopped[0] == signal.SIGUSR1 else signal.SIGTERM)
        deadline = time.monotonic() + 40
        for process in children.values():
            try:
                process.wait(timeout=max(.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        for log in logs:
            log.close()
        for job in jobs:
            job_path = r.directory(job['id'])
            file = job_path / 'runtime.json'
            data = json.loads(file.read_text()) if file.exists() else {}
            if data.get('status') not in r.TERMINAL:
                cancelled = (job_path / 'cancel.request').exists() or (stopped and stopped[0] != signal.SIGUSR1)
                data.update(status='cancelled' if cancelled else 'failed', finished=time.time(),
                            exit_code=None, host=host, error=error or 'Worker ended without a final result')
            if runtime:
                try:
                    runtime.remove_container(dict(job['execution'][host], id=job['id'],
                        job_container='job-scheduler-slurm-' + job['id']))
                except Exception as exc:
                    data.update(status='unknown', cleanup_error=str(exc))
            r.save(file, data)
        if runtime and req:
            try:
                runtime.stop_idle_template(req)
                if started_template and runtime.template_running(req) is True:
                    r.checked(['docker', 'stop', '--time', '10', req['container']], timeout=25)
            except Exception as exc:
                print('Template cleanup: ' + str(exc), flush=True)
    return 0 if all(json.loads((r.directory(i) / 'runtime.json').read_text())['status'] == 'succeeded'
                    for i in ids) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
