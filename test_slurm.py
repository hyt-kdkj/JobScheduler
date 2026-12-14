"""Slurm transport failures, dependencies and allocation lifecycle regressions."""
import contextlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock
import uuid

import scheduler as s
import slurm_backend as b
import slurm_remote as r
import slurm_group as group


class SlurmTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.cfg = s.configuration(s.HERE / 'hosts.json')
        self.q = s.Queue(self.path / 'local')
        self.addCleanup(self.q.db.close)
        p = patch.object(r, 'root', return_value=self.path / 'shared')
        p.start()
        self.addCleanup(p.stop)
        r.root().mkdir()

    def job(self, **spec):
        return s.new_job(self.cfg, dict(command='echo ok', **spec))

    def request(self, job):
        job['allowed_hosts'] = list(job['execution'])
        return dict(action='submit', job=job, worker_source='worker', container_source='runtime')

    def test_configuration_rejects_unmanaged_gpu_sharing_and_bad_resources(self):
        for settings in ({'exclusive': 'no'}, {'time': 'UNLIMITED'}, {'time': '00:00:30'},
                         {'mem': '0'}, {'cpus_per_task': True}, {'partition': '--bad\nopt'},
                         {'submit_host': 'elsewhere'}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                b.settings_for_job(self.cfg, settings)
        self.assertEqual(self.job(slurm={'time': '01:00:00'})['slurm']['time'], '01:00:00')

    def test_direct_dispatch_blocked_with_slurm_configuration(self):
        with patch.object(s, 'remote') as remote, self.assertRaises(RuntimeError):
            s.dispatch_once(self.cfg, self.q)
        remote.assert_not_called()

    def test_jobs_per_node_accepts_integers_from_one_to_max(self):
        self.assertEqual(self.job()['slurm']['jobs_per_node'], r.MAX_JOBS_PER_NODE)
        for size in range(1, r.MAX_JOBS_PER_NODE + 1):
            with self.subTest(size=size):
                self.assertEqual(self.job(slurm={'jobs_per_node': size})['slurm']['jobs_per_node'], size)

    def test_jobs_per_node_rejects_out_of_range_and_noninteger_values(self):
        for size in (0, r.MAX_JOBS_PER_NODE + 1, True, 4.0, '4'):
            with self.subTest(size=size), self.assertRaisesRegex(ValueError, rf'jobs_per_node.*1 to {r.MAX_JOBS_PER_NODE}'):
                self.job(slurm={'jobs_per_node': size})

    def test_request_targets_only_configured_nodes_and_uses_slurm_dependencies(self):
        job = self.job()
        self.request(job)
        with patch.object(r, 'checked', return_value='glockenspiel\nxylophone0\nxylophone1\nmarimba\nxylophone3'):
            args = r.batch_command(job, Path('/shared/job'), ['123', '456'])
        self.assertIn('--exclude=marimba,xylophone3', args)
        self.assertIn('--mem=16G', args)
        self.assertIn('--dependency=afterok:123:456', args)
        self.assertIn('--kill-on-invalid-dep=yes', args)
        self.assertIn('--no-requeue', args)
        self.assertFalse(any(x.startswith('--gres') for x in args))

    def test_same_uuid_submitted_exactly_once_after_lost_response(self):
        req = self.request(self.job(host='glockenspiel'))
        result = subprocess.CompletedProcess([], 0, '4321\n', '')
        with patch.object(r, 'run', return_value=result) as run:
            first = r.main(req)
            second = r.main(req)
        self.assertEqual(first['slurm_id'], '4321')
        self.assertEqual(second['slurm_id'], '4321')
        run.assert_called_once()

    def test_ambiguous_sbatch_timeout_never_resubmits(self):
        req = self.request(self.job(host='glockenspiel'))
        with patch.object(r, 'run', side_effect=subprocess.TimeoutExpired('sbatch', 15)) as run:
            first = r.main(req)
            second = r.main(req)
        self.assertEqual(first['status'], 'unknown')
        self.assertEqual(second['status'], 'unknown')
        run.assert_called_once()

    def test_write_ahead_journal_survives_process_death(self):
        req = self.request(self.job(host='glockenspiel'))
        with patch.object(r, 'run', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            r.main(req)
        saved = json.loads((r.directory(req['job']['id']) / 'job.json').read_text())
        self.assertEqual(saved['status'], 'dispatching')
        saved = r.refresh(saved, {})
        self.assertEqual(saved['status'], 'unknown')
        with patch.object(r, 'run') as run:
            r.main(req)
        run.assert_not_called()

    def test_unknown_submission_is_recovered_by_unique_squeue_name(self):
        job = self.job()
        r.directory(job['id']).mkdir()
        job['status'] = 'unknown'
        live = {'js-' + job['id']: ['88', 'js-' + job['id'], 'PENDING', '(null)', 'Resources']}
        updated = r.refresh(job, live)
        self.assertEqual((updated['status'], updated['slurm_id']), ('queued', '88'))

    def test_finished_runtime_result_survives_disabled_accounting(self):
        job = self.job()
        path = r.directory(job['id'])
        path.mkdir()
        job.update(slurm_id='999', status='running')
        r.save(path / 'runtime.json', dict(status='succeeded', exit_code=0, finished=100))
        with patch.object(r, 'run') as run:
            result = r.refresh(job, {})
        self.assertEqual(result['status'], 'succeeded')
        run.assert_not_called()

    def test_expired_record_is_unknown_and_never_inferred_successful(self):
        job = self.job()
        r.directory(job['id']).mkdir()
        job.update(slurm_id='999', status='running')
        with patch.object(r, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'invalid job')):
            result = r.refresh(job, {})
        self.assertEqual(result['status'], 'unknown')

    def test_pending_cancellation_uses_scancel_full(self):
        job = self.job()
        path = r.directory(job['id'])
        path.mkdir()
        job.update(slurm_id='99', status='queued')
        r.save(path / 'job.json', job)
        with patch.object(r, 'listing', return_value={'js-' + job['id']: ['99', '', 'PENDING', '', 'Resources']}), \
             patch.object(r, 'checked', return_value='') as checked:
            result = r.cancel(job['id'])
        self.assertEqual(result['status'], 'cancelling')
        checked.assert_called_once_with(['scancel', '--full', '99'])

    def test_dispatch_sends_pending_dependencies_to_slurm_without_waiting_for_completion(self):
        parent = self.job(name='parent')
        child = self.job(name='child', depends_on=[parent['id']])
        legacy = dict(self.job(name='old-direct'), backend='direct')
        self.q.add_many([child, parent, legacy])
        requests = []
        def rpc(cfg, req):
            if req['action'] == 'sync':
                return {'jobs': []}
            requests.append(req)
            return dict(req['job'], status='queued', slurm_id=str(len(requests)))
        with patch.object(b, 'rpc', side_effect=rpc), patch.object(s, 'remote') as direct, \
             contextlib.redirect_stdout(io.StringIO()):
            b.dispatch(self.cfg, self.q)
        direct.assert_not_called()
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0]['job']['id'], parent['id'])
        self.assertEqual(requests[1]['dependencies'], ['1'])
        self.assertNotIn('slurm_id', self.q.get(legacy['id']))

    def test_missing_remote_journal_allows_same_id_retry_but_shared_unknown_does_not(self):
        job = self.job()
        job.update(status='dispatching', connection_error='lost ssh')
        self.q.put(job)
        with patch.object(b, 'rpc', return_value={'jobs': []}):
            b.sync(self.cfg, self.q)
        self.assertEqual(self.q.get(job['id'])['status'], 'queued')
        remote = dict(job, status='unknown', error='ambiguous sbatch')
        with patch.object(b, 'rpc', return_value={'jobs': [remote]}):
            b.sync(self.cfg, self.q)
        self.assertEqual(self.q.get(job['id'])['status'], 'unknown')

    def test_worker_rejects_execution_outside_allocation_before_docker(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            r.worker(uuid.uuid4().hex)

    def test_worker_failure_and_cancel_always_cleanup_owned_container(self):
        for error in (RuntimeError('gpu unavailable'), r.Interrupted()):
            with self.subTest(error=type(error).__name__):
                job = self.job()
                path = r.directory(job['id'])
                path.mkdir()
                host = next(iter(job['execution']))
                job.update(allowed_hosts=list(job['execution']), probe_settings={host: {}})
                r.save(path / 'job.json', job)
                runtime = Mock()
                runtime.root_dir.return_value = self.path / 'host'
                runtime.probe.side_effect = error
                # For Interrupted, exercise the installed TERM handler to set
                # its reason, exactly as scancel delivers it during preparation.
                signals = {}
                if isinstance(error, r.Interrupted):
                    runtime.probe.side_effect = lambda req: signals[r.signal.SIGTERM](15, None)
                with patch.dict(os.environ, {'SLURM_JOB_ID': '123', 'SLURM_JOB_NODELIST': host}), \
                     patch.object(r.socket, 'gethostname', return_value=host), \
                     patch.object(r.importlib.util, 'spec_from_file_location'), \
                     patch.object(r.importlib.util, 'module_from_spec', return_value=runtime), \
                     patch.object(r.signal, 'signal', side_effect=lambda sig, fn: signals.update({sig: fn})):
                    r.worker(job['id'])
                runtime.remove_container.assert_called_once()
                runtime.stop_idle_template.assert_called_once()
                data = json.loads((path / 'runtime.json').read_text())
                self.assertEqual(data['status'], 'cancelled' if isinstance(error, r.Interrupted) else 'failed')


    def test_interrupted_initial_setup_stops_template_started_in_allocation(self):
        job = self.job()
        path = r.directory(job['id'])
        path.mkdir()
        host = next(iter(job['execution']))
        job.update(allowed_hosts=list(job['execution']), probe_settings={host: {}})
        r.save(path / 'job.json', job)
        runtime = Mock()
        runtime.root_dir.return_value = self.path / 'host'
        runtime.template_running.side_effect = [False, True]
        runtime.probe.side_effect = RuntimeError('dependency install failed')
        runtime.run.return_value = subprocess.CompletedProcess([], 0, '', '')
        with patch.dict(os.environ, {'SLURM_JOB_ID': '123', 'SLURM_JOB_NODELIST': host}), \
             patch.object(r.socket, 'gethostname', return_value=host), \
             patch.object(r.importlib.util, 'spec_from_file_location'), \
             patch.object(r.importlib.util, 'module_from_spec', return_value=runtime), \
             patch.object(r.signal, 'signal'), contextlib.redirect_stdout(io.StringIO()):
            r.worker(job['id'])
        runtime.run.assert_called_once_with(['docker', 'stop', '--time', '10', job['execution'][host]['container']])

    def test_new_jobs_exclude_xylophone3_and_unsupported_gpu_models(self):
        job = self.job()
        b.prepare(self.cfg, job)
        self.assertNotIn('xylophone3', job['allowed_hosts'])
        for settings in job['probe_settings'].values():
            self.assertEqual(settings['excluded_gpu_names'], ['P100', 'RTX 5070 Ti'])


    def test_cancel_before_delayed_submit_prevents_launch_on_another_connection(self):
        job = self.job(host='glockenspiel')
        cancelled = r.main({'action': 'cancel', 'id': job['id'], 'job': job})
        self.assertEqual(cancelled['status'], 'cancelled')
        with patch.object(r, 'run') as run:
            result = r.main(self.request(job))
        self.assertEqual(result['status'], 'cancelled')
        run.assert_not_called()


    def group_request(self, size=2):
        jobs = [self.job(host='glockenspiel', slurm={'jobs_per_node': size, 'cpus_per_task': 2})
                for _ in range(size)]
        for job in jobs:
            b.prepare(self.cfg, job)
        return dict(action='submit_group', jobs=jobs, worker_source='worker',
                    container_source='runtime', group_source='group')

    def test_group_sbatch_is_idempotent_and_members_share_allocation_id(self):
        req = self.group_request()
        with patch.object(r, 'run', return_value=subprocess.CompletedProcess([], 0, '1234', '')) as run:
            first = r.main(req)['jobs']
            second = r.main(req)['jobs']
        run.assert_called_once()
        self.assertEqual([j['slurm_id'] for j in first], ['1234', '1234'])
        self.assertEqual([j['slurm_id'] for j in second], ['1234', '1234'])
        self.assertEqual(first[1]['allocation_id'], first[0]['id'])

    def test_four_jobs_share_one_slurm_id_and_request_all_cpus(self):
        req = self.group_request(4)
        with patch.object(r, 'run', return_value=subprocess.CompletedProcess([], 0, '1234', '')) as run:
            results = r.main(req)['jobs']
        run.assert_called_once()
        self.assertIn('--cpus-per-task=8', run.call_args.args[0])
        ids = [job['id'] for job in results]
        self.assertEqual(len(ids), 4)
        for job in results:
            self.assertEqual(job['slurm_id'], '1234')
            self.assertEqual(job['allocation_id'], ids[0])
            self.assertEqual(job['allocation_members'], ids)

    def test_group_timeout_never_resubmits_either_member(self):
        req = self.group_request()
        with patch.object(r, 'run', side_effect=subprocess.TimeoutExpired('sbatch', 15)) as run:
            first = r.main(req)['jobs']
            second = r.main(req)['jobs']
        run.assert_called_once()
        self.assertTrue(all(j['status'] == 'unknown' for j in first + second))

    def test_partial_group_journal_cannot_create_duplicate_allocation(self):
        req = self.group_request()
        first = req['jobs'][0]
        path = r.directory(first['id'])
        path.mkdir()
        r.save(path / 'group.json', {'members': [j['id'] for j in req['jobs']]})
        r.save(path / 'job.json', dict(first, status='dispatching'))
        with patch.object(r, 'run') as run:
            result = r.main(req)['jobs']
        run.assert_not_called()
        self.assertEqual(result[1]['status'], 'unknown')

    def test_cancel_one_group_member_does_not_cancel_sibling_allocation(self):
        req = self.group_request(4)
        with patch.object(r, 'run', return_value=subprocess.CompletedProcess([], 0, '1234', '')):
            jobs = r.main(req)['jobs']
        live = {'js-' + jobs[0]['id']: ['1234', '', 'RUNNING', 'glockenspiel', 'None']}
        for job in jobs:
            r.save(r.directory(job['id']) / 'runtime.json', dict(status='running'))
        with patch.object(r, 'listing', return_value=live), patch.object(r, 'checked') as checked:
            result = r.cancel(jobs[0]['id'])
        checked.assert_not_called()
        self.assertTrue((r.directory(jobs[0]['id']) / 'cancel.request').exists())
        for job in jobs[1:]:
            self.assertFalse((r.directory(job['id']) / 'cancel.request').exists())
        self.assertEqual(result['status'], 'cancelling')

    def test_shared_member_maps_to_leaders_squeue_row(self):
        job = self.job()
        r.directory(job['id']).mkdir()
        leader = uuid.uuid4().hex
        job['allocation_id'] = leader
        live = {'js-' + leader: ['77', '', 'RUNNING', 'glockenspiel', 'None']}
        result = r.refresh(job, live)
        self.assertEqual((result['slurm_id'], result['status']), ('77', 'running'))

    def gpu(self, index, free=10000, **overrides):
        return dict(dict(uuid=f'GPU-{index}', excluded=False, idle=True,
                         available_mib=free, name='GTX 1080 Ti'), **overrides)

    def test_gpu_plan_spreads_four_jobs_across_idle_eligible_devices(self):
        jobs = self.group_request(4)['jobs']
        for job in jobs:
            job['_allocated_host'] = 'glockenspiel'
        devices = [self.gpu(i) for i in range(3)]
        plan = group.assignments(jobs, devices + [self.gpu(3, excluded=True), self.gpu(4, idle=False)])
        self.assertCountEqual([gpu['uuid'] for gpu in plan.values()], ['GPU-0', 'GPU-1', 'GPU-2', 'GPU-0'])

    def test_gpu_plan_shares_one_gpu_within_slots_and_vram_after_headroom(self):
        jobs = self.group_request(4)['jobs']
        for job in jobs:
            job['_allocated_host'] = 'glockenspiel'
        settings = jobs[0]['probe_settings']['glockenspiel']
        budget = 9216 - settings['gpu_memory_headroom_mib']
        gpu = self.gpu(0, budget)
        self.assertEqual(group.assignments(jobs, [gpu]), {job['id']: gpu for job in jobs})
        with self.assertRaisesRegex(RuntimeError, 'slots/VRAM'):
            group.assignments(jobs, [self.gpu(0, budget - 1)])
        settings['max_jobs_per_gpu'] = 3
        with self.assertRaisesRegex(RuntimeError, 'slots/VRAM'):
            group.assignments(jobs, [gpu])

    def test_gpu_plan_retries_placement_when_spreading_would_exhaust_vram(self):
        jobs = self.group_request(4)['jobs']
        for job, memory in zip(jobs, (6000, 5000, 3000, 3000)):
            job.update(_allocated_host='glockenspiel', min_free_mib=memory)
        plan = group.assignments(jobs, [self.gpu(0, 11000), self.gpu(1, 6000)])
        self.assertEqual([plan[job['id']]['uuid'] for job in jobs], ['GPU-0', 'GPU-0', 'GPU-1', 'GPU-1'])

    def test_coordinator_preserves_each_worker_result_and_cleans_all_members(self):
        host = 'glockenspiel'
        for size in (2, 3, 4):
            with self.subTest(size=size):
                jobs = self.group_request(size)['jobs']
                ids = [job['id'] for job in jobs]
                for job in jobs:
                    path = r.directory(job['id'])
                    path.mkdir()
                    r.save(path / 'job.json', job)
                r.save(r.directory(ids[0]) / 'group.json', {'members': ids})
                outcomes = [('failed', 124), ('cancelled', None), ('failed', 7), ('succeeded', 0)]
                workers = {job_id: Mock() for job_id in ids}
                for worker in workers.values():
                    worker.poll.return_value = None
                runtime = Mock()
                runtime.root_dir.return_value = self.path / 'host'
                runtime.template_running.return_value = True
                runtime.probe.return_value = {'gpus': [self.gpu(0)]}

                def start_worker(command, **kwargs):
                    job_id = command[-1]
                    if job_id == ids[1]:
                        (r.directory(job_id) / 'cancel.request').touch()
                    return workers[job_id]

                def finish_workers(_seconds):
                    for job_id, (status, code) in zip(ids, outcomes):
                        r.save(r.directory(job_id) / 'runtime.json', dict(status=status, exit_code=code))
                        workers[job_id].poll.return_value = code if code is not None else -signal.SIGTERM

                with patch.dict(os.environ, {'SLURM_JOB_ID': '123', 'SLURM_JOB_NODELIST': host}), \
                     patch.object(group.socket, 'gethostname', return_value=host), \
                     patch.object(group.importlib.util, 'spec_from_file_location'), \
                     patch.object(group.importlib.util, 'module_from_spec', return_value=runtime), \
                     patch.object(group.signal, 'signal'), \
                     patch.object(group.os, 'sched_getaffinity', return_value=set(range(size * 2))), \
                     patch.object(group.subprocess, 'Popen', side_effect=start_worker), \
                     patch.object(group.time, 'sleep', side_effect=finish_workers), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(group.main(ids[0]), 1)

                workers[ids[1]].send_signal.assert_called_once_with(signal.SIGTERM)
                for job_id in [ids[0], *ids[2:]]:
                    workers[job_id].send_signal.assert_not_called()
                self.assertCountEqual([c.args[0]['id'] for c in runtime.remove_container.call_args_list], ids)
                runtime.stop_idle_template.assert_called_once()
                for index, job_id in enumerate(ids):
                    workers[job_id].wait.assert_called_once()
                    path = r.directory(job_id)
                    result = json.loads((path / 'runtime.json').read_text())
                    self.assertEqual((result['status'], result['exit_code']), outcomes[index])
                    assignment = json.loads((path / 'assignment.json').read_text())
                    self.assertEqual(assignment['cpus'], [index, index + size])

    def test_dispatch_groups_three_and_four_jobs_and_submits_leftover_alone(self):
        jobs = [self.job(host='glockenspiel', slurm={'jobs_per_node': size}) for size in
                (3, 4, 3, 4, 4, 3, 4, 4)]
        self.q.add_many(jobs)
        requests = []
        def rpc(cfg, req):
            if req['action'] == 'sync':
                return {'jobs': []}
            requests.append(req)
            slurm_id = str(len(requests))
            if req['action'] == 'submit_group':
                return {'jobs': [dict(j, slurm_id=slurm_id, status='queued') for j in req['jobs']]}
            return dict(req['job'], slurm_id=slurm_id, status='queued')
        with patch.object(b, 'rpc', side_effect=rpc), contextlib.redirect_stdout(io.StringIO()):
            b.dispatch(self.cfg, self.q)
        self.assertEqual([req['action'] for req in requests], ['submit_group', 'submit_group', 'submit'])
        self.assertEqual([len(req['jobs']) for req in requests[:2]], [3, 4])
        self.assertEqual([j['slurm_id'] for j in self.q.all()], ['1', '2', '1', '2', '2', '1', '2', '3'])

    def test_dispatch_preserves_existing_allocation_and_saved_pair_limit(self):
        existing = self.group_request()['jobs']
        ids = [job['id'] for job in existing]
        for job, status in zip(existing, ('running', 'queued')):
            job.update(status=status, slurm_id='123', allocation_id=ids[0], allocation_members=ids)
        waiting = [self.job(slurm={'jobs_per_node': 2}) for _ in range(2)]
        self.q.add_many(existing + waiting)

        def rpc(_cfg, request):
            if request['action'] == 'sync':
                return {'jobs': existing}
            self.assertEqual(request['action'], 'submit_group')
            self.assertEqual([job['id'] for job in request['jobs']], [job['id'] for job in waiting])
            return {'jobs': [dict(job, slurm_id='456', status='queued') for job in request['jobs']]}

        with patch.object(b, 'rpc', side_effect=rpc) as call, contextlib.redirect_stdout(io.StringIO()):
            b.dispatch(self.cfg, self.q)
        self.assertEqual(call.call_count, 2)
        self.assertEqual([self.q.get(job['id']) for job in existing], existing)

    def test_grouping_excludes_dependencies_and_single_job_opt_out(self):
        job = self.job()
        self.assertIsNotNone(b.group_key(self.cfg, job, set()))
        self.assertIsNone(b.group_key(self.cfg, job, {job['id']}))
        self.assertIsNone(b.group_key(self.cfg, self.job(depends_on=['parent']), set()))
        for settings in ({'jobs_per_node': 1}, {'gres': 'gpu:1'}):
            with self.subTest(settings=settings):
                self.assertIsNone(b.group_key(self.cfg, self.job(slurm=settings), set()))

    def test_grouping_requires_matching_project_and_hosts_and_enough_host_slots(self):
        job = self.job()
        key = b.group_key(self.cfg, job, set())
        self.assertNotEqual(key, b.group_key(self.cfg, dict(job, project='other'), set()))
        execution = {host: job['execution'][host] for host in ['glockenspiel', 'xylophone0']}
        self.assertNotEqual(key, b.group_key(self.cfg, dict(job, execution=execution), set()))
        self.assertIsNone(b.group_key(dict(self.cfg, max_jobs_per_host=3), job, set()))
        self.cfg['hosts'][-1]['max_jobs_per_host'] = 3
        self.assertIsNone(b.group_key(self.cfg, job, set()))
        self.assertIsNotNone(b.group_key(self.cfg, self.job(host='glockenspiel'), set()))


if __name__ == '__main__':
    unittest.main()
