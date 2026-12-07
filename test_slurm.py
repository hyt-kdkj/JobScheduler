"""Slurm transport failures, dependencies and allocation lifecycle regressions."""
import contextlib
import io
import json
import os
from pathlib import Path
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
        for settings in ({'exclusive': False}, {'time': 'UNLIMITED'}, {'time': '00:00:30'},
                         {'mem': '0'}, {'cpus_per_task': True}, {'partition': '--bad\nopt'},
                         {'submit_host': 'elsewhere'}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                b.settings_for_job(self.cfg, settings)
        self.assertEqual(self.job(slurm={'time': '01:00:00'})['slurm']['time'], '01:00:00')

    def test_direct_dispatch_blocked_with_slurm_configuration(self):
        with patch.object(s, 'remote') as remote, self.assertRaises(RuntimeError):
            s.dispatch_once(self.cfg, self.q)
        remote.assert_not_called()

    def test_request_targets_only_configured_nodes_and_uses_slurm_dependencies(self):
        job = self.job()
        self.request(job)
        with patch.object(r, 'checked', return_value='glockenspiel\nxylophone0\nxylophone1\nmarimba\nxylophone3'):
            args = r.batch_command(job, Path('/shared/job'), ['123', '456'])
        self.assertIn('--exclude=marimba', args)
        self.assertIn('--exclusive', args)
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

    def test_new_jobs_include_xylophone3_execution_configuration(self):
        self.assertIn('xylophone3', self.job()['execution'])


    def test_cancel_before_delayed_submit_prevents_launch_on_another_connection(self):
        job = self.job(host='glockenspiel')
        cancelled = r.main({'action': 'cancel', 'id': job['id'], 'job': job})
        self.assertEqual(cancelled['status'], 'cancelled')
        with patch.object(r, 'run') as run:
            result = r.main(self.request(job))
        self.assertEqual(result['status'], 'cancelled')
        run.assert_not_called()


    def group_request(self):
        jobs = [self.job(host='glockenspiel') for _ in range(2)]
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
        req = self.group_request()
        with patch.object(r, 'run', return_value=subprocess.CompletedProcess([], 0, '1234', '')):
            jobs = r.main(req)['jobs']
        live = {'js-' + jobs[0]['id']: ['1234', '', 'RUNNING', 'glockenspiel', 'None']}
        for job in jobs:
            r.save(r.directory(job['id']) / 'runtime.json', dict(status='running'))
        with patch.object(r, 'listing', return_value=live), patch.object(r, 'checked') as checked:
            result = r.cancel(jobs[0]['id'])
        checked.assert_not_called()
        self.assertTrue((r.directory(jobs[0]['id']) / 'cancel.request').exists())
        self.assertFalse((r.directory(jobs[1]['id']) / 'cancel.request').exists())
        self.assertEqual(result['status'], 'cancelling')

    def test_shared_member_maps_to_leaders_squeue_row(self):
        job = self.job()
        r.directory(job['id']).mkdir()
        leader = uuid.uuid4().hex
        job['allocation_id'] = leader
        live = {'js-' + leader: ['77', '', 'RUNNING', 'glockenspiel', 'None']}
        result = r.refresh(job, live)
        self.assertEqual((result['slurm_id'], result['status']), ('77', 'running'))

    def test_gpu_plan_prefers_separate_devices_and_honors_vram_and_slots(self):
        req = self.group_request()
        jobs = req['jobs']
        for job in jobs:
            job['_allocated_host'] = 'glockenspiel'
        def gpu(i, free=10000):
            return dict(uuid='GPU-'+str(i), excluded=False, idle=True,
                        available_mib=free, name='GTX 1080 Ti')
        plan = group.assignments(jobs, [gpu(0), gpu(1), gpu(2)])
        self.assertEqual(len({g['uuid'] for g in plan.values()}), 2)
        plan = group.assignments(jobs, [gpu(0)])
        self.assertEqual(len(plan), 2)
        with self.assertRaises(RuntimeError):
            group.assignments(jobs, [gpu(0, 3000)])
        jobs[0]['probe_settings']['glockenspiel']['max_jobs_per_gpu'] = 1
        with self.assertRaises(RuntimeError):
            group.assignments(jobs, [gpu(0)])

    def test_dispatch_pairs_two_jobs_and_third_gets_separate_allocation(self):
        jobs = [self.job(host='glockenspiel') for _ in range(3)]
        self.q.add_many(jobs)
        requests = []
        def rpc(cfg, req):
            if req['action'] == 'sync':
                return {'jobs': []}
            requests.append(req)
            if req['action'] == 'submit_group':
                return {'jobs': [dict(j, slurm_id='1', status='queued') for j in req['jobs']]}
            return dict(req['job'], slurm_id='2', status='queued')
        with patch.object(b, 'rpc', side_effect=rpc), contextlib.redirect_stdout(io.StringIO()):
            b.dispatch(self.cfg, self.q)
        self.assertEqual([r['action'] for r in requests], ['submit_group', 'submit'])
        self.assertEqual([j['slurm_id'] for j in self.q.all()], ['1', '1', '2'])

    def test_grouping_excludes_dependencies_and_single_job_opt_out(self):
        job = self.job()
        self.assertIsNotNone(b.pair_key(self.cfg, job, set()))
        self.assertIsNone(b.pair_key(self.cfg, job, {job['id']}))
        job['depends_on'] = ['parent']
        self.assertIsNone(b.pair_key(self.cfg, job, set()))
        job.pop('depends_on')
        job['slurm']['jobs_per_node'] = 1
        self.assertIsNone(b.pair_key(self.cfg, job, set()))


if __name__ == '__main__':
    unittest.main()
