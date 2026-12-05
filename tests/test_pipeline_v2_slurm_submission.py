"""Mocked-only integration: no REST routes and no Slurm network traffic."""
import json
from types import SimpleNamespace

import pytest

from caesar_rest.pipeline.submission import slurm_submission as submission
from caesar_rest.pipeline.submission import job_binding as binding
from caesar_rest.pipeline import manager
from caesar_rest.slurm_environment import SlurmExecutionEnvironment

def _prepared():
	claim = binding.SubmissionClaim('alice', 'p1', 'run1', 'a' * 32)
	return {'claim': claim, 'assets': {
		'version': 2, 'run_id': 'run1', 'job_id': 'j1',
		'workspace_cluster': '/jobs/job_j1',
		'staging_spec_cluster': '/jobs/job_j1/staging_spec.json',
		'execution_spec_cluster': '/jobs/job_j1/execution_spec.json',
		'worker_cluster': '/jobs/job_j1/caesar-pipeline-worker.pyz',
		'worker_sha256': 'a' * 64
	}}


class Scheduler:
	cluster_batch_workdir = '/home/slurm'
	cluster_queue = ''
	cluster_account = ''
	
	def __init__(self, result):
		self.result = result
		self.calls = []

	def check_submit_vars(self):
		return 0

	def submit_job(self, payload):
		self.calls.append(json.loads(payload))
		if isinstance(self.result, Exception):
			raise self.result
		return self.result


@pytest.fixture
def events(monkeypatch):
	items = []
	monkeypatch.setattr(
		binding,
		'begin_submission_intent',
		lambda *args: {'attempt_id': 'a' * 32}
	)
	monkeypatch.setattr(
		binding,
		'finish_submission',
		lambda *a: items.append(('finish', a[1:]))
	)
	monkeypatch.setattr(
		binding,
		'fail_submission',
		lambda *a, **k: items.append(('fail', k))
	)
	return items


def test_script_stages_before_execution_and_checks_worker():
	p = json.loads(submission.build_v2_slurm_payload(_prepared()['assets'], 'pipeline1', '/home/slurm'))
	lines = p['script'].splitlines()
	assert lines[0:2] == ['#!/bin/bash', 'set -e']
	assert 'sha256sum -c --status' in lines[2]
	assert " prepare " in lines[3]
	assert " execute " in lines[4]
	assert p['job']['name'] == 'pipeline1'

def test_configured_batch_environment_precedes_worker_execution():

	env= SlurmExecutionEnvironment(
		module_init='/etc/profile.d/modules.sh',
		modules='Python-3.12.9,singularity-4.3.1',
		container_executable='/opt/tools/singularity/bin/singularity'
	)

	payload= json.loads(
		submission.build_v2_slurm_payload(
			_prepared()['assets'],
			'pipeline1',
			'/home/slurm',
			python_executable='/opt/python/bin/python3',
			batch_environment=env
		)
	)

	script= payload['script']

	assert script.startswith('#!/bin/bash\nset -e\n')

	assert 'source /etc/profile.d/modules.sh' in script
	assert 'module load Python-3.12.9' in script
	assert 'module load singularity-4.3.1' in script

	assert script.index(
		'module load Python-3.12.9'
	) < script.index(
		'module load singularity-4.3.1'
	)

	assert script.index(
		'module load singularity-4.3.1'
	) < script.index(
		'sha256sum'
	)

	assert '/opt/python/bin/python3' in script

	assert payload['job']['environment'][
		'CAESAR_CONTAINER_EXECUTABLE'
	] == '/opt/tools/singularity/bin/singularity'


def test_scheduler_propagates_batch_environment(events):

	scheduler= Scheduler({
		'job_id': 123,
		'errors': []
	})

	scheduler.execution_environment= SlurmExecutionEnvironment(
		module_init='/etc/profile.d/modules.sh',
		modules='Python-3.12.9,singularity-4.3.1',
		container_executable='/opt/bin/apptainer'
	)

	result= submission.submit_claimed_v2(
		_prepared(),
		scheduler,
		'pipeline1',
		python_executable='/opt/python/bin/python3'
	)

	assert result['status'] == 'SUBMITTED'
	assert len(scheduler.calls) == 1

	payload= scheduler.calls[0]

	assert 'module load Python-3.12.9' in payload['script']

	assert payload['job']['environment'][
		'CAESAR_CONTAINER_EXECUTABLE'
	] == '/opt/bin/apptainer'
	
def test_scheduler_accepts(events):
	s = Scheduler({'job_id': 123, 'errors': []})
	result = submission.submit_claimed_v2(_prepared(), s, 'pipeline1')
	assert result['status'] == 'SUBMITTED'
	assert result['scheduler_pid'] == 123
	assert [e[0] for e in events] == ['finish']
	assert len(s.calls) == 1


def test_timeout_like_missing_reply_is_uncertain(events):
	s = Scheduler(None)
	with pytest.raises(manager.PipelineError):
		submission.submit_claimed_v2(_prepared(), s, 'pipeline1')
	assert events == [('fail', {'uncertain': True, 'job_id': 'j1'})]


def test_explicit_rejection_is_definite(events):
	s = Scheduler({'errors': [{'error': 'invalid partition'}]})
	with pytest.raises(manager.PipelineError):
		submission.submit_claimed_v2(_prepared(), s, 'pipeline1')
	assert events == [('fail', {'uncertain': False, 'job_id': 'j1'})]


def test_exception_after_request_is_uncertain(events):
	s = Scheduler(TimeoutError('timeout'))
	with pytest.raises(manager.PipelineError):
		submission.submit_claimed_v2(_prepared(), s, 'pipeline1')
	assert events == [('fail', {'uncertain': True, 'job_id': 'j1'})]


def test_invalid_payload_does_not_call_scheduler(events):
	s = Scheduler({'job_id': 1})
	with pytest.raises(manager.PipelineError):
		submission.submit_claimed_v2(_prepared(), s, 'bad job name')
	assert s.calls == []
	assert events == []
	
	
def test_failure_after_intent_before_slurm(monkeypatch, events):
	prepared = _prepared()
	scheduler = Scheduler({'job_id': 123, 'errors': []})

	def invalid_comment(attempt_id):
		raise ValueError('Simulated payload finalization failure')

	monkeypatch.setattr(
		submission,
		'attempt_comment',
		invalid_comment
	)

	with pytest.raises(
		manager.PipelineError,
		match='payload finalization failed'
	):
		submission.submit_claimed_v2(
			prepared,
			scheduler,
			'pipeline1'
		)

	# No scheduler submission must occur.
	assert scheduler.calls == []

	# The claim is consumed and failure is recorded.
	assert events == [
		(
			'fail',
			{
				'uncertain': False,
				'job_id': 'j1'
			}
		)
	]
	
def test_accepted_job_finalization_failure_is_uncertain(monkeypatch, events):
	def fail_finish(*args):
		raise manager.PipelineError(
			'Simulated database finalization failure', 500
		)

	monkeypatch.setattr(binding, 'finish_submission', fail_finish)

	scheduler = Scheduler({'job_id': 123, 'errors': []})

	with pytest.raises(
		manager.PipelineError,
		match='Job accepted but persistence uncertain'
	):
		submission.submit_claimed_v2(
			_prepared(), scheduler, 'pipeline1'
		)

	assert len(scheduler.calls) == 1
	assert events == [
		('fail', {'uncertain': True, 'job_id': 'j1'})
	]


def test_accepted_job_failure_recording_also_fails(monkeypatch, events):
	def fail_finish(*args):
		raise manager.PipelineError(
			'Simulated database finalization failure', 500
		)

	def fail_record(*args, **kwargs):
		raise manager.PipelineError(
			'Submission failure state could not be recorded', 500
		)

	monkeypatch.setattr(binding, 'finish_submission', fail_finish)
	monkeypatch.setattr(binding, 'fail_submission', fail_record)

	scheduler = Scheduler({'job_id': 123, 'errors': []})

	with pytest.raises(
		manager.PipelineError,
		match='administrative reconciliation required'
	):
		submission.submit_claimed_v2(
			_prepared(), scheduler, 'pipeline1'
		)

	# Never submit the accepted job again.
	assert len(scheduler.calls) == 1
	
@pytest.mark.parametrize(
	'reply',
	[
		None,
		{'errors': [{'error': 'invalid partition'}]}
	]
)
def test_scheduler_reply_failure_recording_fails(
		monkeypatch, events, reply):

	def fail_record(*args, **kwargs):
		raise manager.PipelineError(
			'Simulated database persistence failure', 500
		)

	monkeypatch.setattr(
		binding, 'fail_submission', fail_record
	)

	scheduler = Scheduler(reply)

	with pytest.raises(
		manager.PipelineError,
		match='administrative reconciliation required'
	):
		submission.submit_claimed_v2(
			_prepared(), scheduler, 'pipeline1'
		)

	assert len(scheduler.calls) == 1


def test_scheduler_exception_failure_recording_fails(
		monkeypatch, events):

	def fail_record(*args, **kwargs):
		raise manager.PipelineError(
			'Simulated database persistence failure', 500
		)

	monkeypatch.setattr(
		binding, 'fail_submission', fail_record
	)

	scheduler = Scheduler(TimeoutError('Slurm timeout'))

	with pytest.raises(
		manager.PipelineError,
		match='administrative reconciliation required'
	):
		submission.submit_claimed_v2(
			_prepared(), scheduler, 'pipeline1'
		)

	assert len(scheduler.calls) == 1
	
@pytest.mark.parametrize(
	'partition,account',
	[
		('', ''),
		('compute', ''),
		('', 'caesar-project'),
		('compute', 'caesar-project')
	]
)
def test_v2_slurm_scheduling_options(partition, account):

	payload = json.loads(
		submission.build_v2_slurm_payload(
			_prepared()['assets'],
			'pipeline1',
			'/home/slurm',
			partition=partition,
			account=account
		)
	)

	job = payload['job']

	if partition:
		assert job['partition'] == partition
	else:
		assert 'partition' not in job

	if account:
		assert job['account'] == account
	else:
		assert 'account' not in job	
		
def test_v2_submission_propagates_scheduling_options(events):

	scheduler = Scheduler({
		'job_id': 123,
		'errors': []
	})

	scheduler.cluster_queue = 'compute'
	scheduler.cluster_account = 'caesar-project'

	submission.submit_claimed_v2(
		_prepared(),
		scheduler,
		'pipeline1'
	)

	assert len(scheduler.calls) == 1

	job = scheduler.calls[0]['job']

	assert job['partition'] == 'compute'
	assert job['account'] == 'caesar-project'
	
			
