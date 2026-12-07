"""Read physical GPUs without starting containers or allocating compute work."""
import csv
import io
import json
import os
from pathlib import Path
import re
import subprocess


def inspect():
    env = os.environ.copy()
    kernel = Path('/proc/driver/nvidia/version').read_text()
    version = re.search(r'\b(\d+\.\d+\.\d+)\b', kernel)
    if version:
        library = Path.home() / ('workspace/.job-scheduler/nvidia-driver-' + version[1] + '/lib')
        if library.is_dir():
            env['LD_LIBRARY_PATH'] = str(library) + ':' + env.get('LD_LIBRARY_PATH', '')
    fields = 'index,uuid,name,memory.total,memory.used,utilization.gpu'
    result = subprocess.run(['nvidia-smi', '--query-gpu=' + fields, '--format=csv,noheader,nounits'],
                            env=env, capture_output=True, text=True, timeout=10)
    if result.returncode:
        raise RuntimeError((result.stderr + result.stdout).strip())
    gpus = []
    for row in csv.reader(io.StringIO(result.stdout)):
        index, gpu_id, name, total, used, utilization = [x.strip() for x in row]
        gpus.append(dict(index=int(index), uuid=gpu_id, name=name, total_mib=int(total),
                         used_mib=int(used), utilization=int(utilization)))
    apps = subprocess.run(['nvidia-smi', '--query-compute-apps=gpu_uuid,pid,used_gpu_memory',
                           '--format=csv,noheader,nounits'], env=env, capture_output=True, text=True, timeout=10)
    if apps.returncode:
        raise RuntimeError('Cannot inspect GPU processes: ' + apps.stderr.strip())
    processes = []
    for row in csv.reader(io.StringIO(apps.stdout)):
        if row and row[0].strip().startswith('GPU-'):
            processes.append(dict(gpu=row[0].strip(), pid=int(row[1].strip()), memory_mib=row[2].strip()))
    return dict(gpus=gpus, processes=processes, driver=version[1] if version else kernel.strip())


def inventory(cfg):
    import scheduler as s
    from concurrent.futures import ThreadPoolExecutor
    import shlex
    source = Path(__file__).read_text()
    command = shlex.join(['python3', '-c', source + '\ntry:\n print(json.dumps(inspect()))\nexcept Exception as exc:\n print(json.dumps({"error": str(exc)}))\n'])
    def one(entry):
        host = entry['ssh']
        try:
            with s.ssh_connection_slot(host, timeout=2):
                result = subprocess.run(s.ssh_command(read_only=True) + [host, command],
                                        capture_output=True, text=True, timeout=30)
            if result.returncode:
                if s.SSH_GATEWAY:
                    s.SSH_GATEWAY.check_failure(result.stderr)
                raise RuntimeError(result.stderr.strip()[-1000:])
            data = json.loads(result.stdout)
            for gpu in data.get('gpus', []):
                gpu['excluded'] = (gpu['uuid'] in entry.get('excluded_gpu_uuids', cfg.get('excluded_gpu_uuids', []))
                    or any(k.casefold() in gpu['name'].casefold() for k in
                           cfg.get('excluded_gpu_names', []) + entry.get('excluded_gpu_names', [])))
            return host, data
        except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as exc:
            return host, {'error': str(exc)}
    with ThreadPoolExecutor(max_workers=min(4, len(cfg['hosts']))) as pool:
        return dict(pool.map(one, cfg['hosts']))
