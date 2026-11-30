"""Regression tests for Slurm REST accounting lookup."""

from types import SimpleNamespace

import pytest
import requests
import json

from caesar_rest import slurm_client


def accounting_job(
		job_id=18500,
		state='COMPLETED',
		exit_code=0,
		exit_status='SUCCESS'):

	return {
		'job_id': job_id,
		'state': {
			'current': state,
			'previous': 'None'
		},
		'exit_code': {
			'status': exit_status,
			'return_code': exit_code
		},
		'derived_exit_code': {
			'status': exit_status,
			'return_code': exit_code
		},
		'time': {
			'elapsed': 156
		}
	}


def make_client(monkeypatch, payload, status_code=200):
	client = slurm_client.SlurmJobManager()
	client.username = 'caesar'
	client.token = 'test-token'
	client.cluster_url = (
		'http://127.0.0.1:6820/slurm/v0.0.36'
	)

	monkeypatch.setattr(
		client,
		'is_token_active',
		lambda: True
	)

	calls = []

	def fake_get(url, headers, timeout):
		calls.append({
			'url': url,
			'headers': headers,
			'timeout': timeout
		})

		def raise_for_status():
			if status_code >= 400:
				raise requests.HTTPError('HTTP error')

		return SimpleNamespace(
			json=lambda: payload,
			raise_for_status=raise_for_status
		)

	monkeypatch.setattr(
		slurm_client.requests,
		'get',
		fake_get
	)

	return client, calls


def test_completed_accounting_job(monkeypatch):
	client, calls = make_client(
		monkeypatch,
		{
			'errors': [],
			'jobs': [accounting_job()]
		}
	)

	result = client.get_accounting_job_status(18500)

	assert result['pid'] == '18500'
	assert result['state'] == 'SUCCESS'
	assert result['exit_code'] == 0
	assert result['elapsed_time'] == 156

	assert calls[0]['url'] == (
		'http://127.0.0.1:6820/'
		'slurmdb/v0.0.36/job/18500'
	)


@pytest.mark.parametrize(
	'raw_state,exit_code,exit_status,expected',
	[
		('COMPLETED', 1, 'ERROR', 'FAILURE'),
		('COMPLETED', 0, 'ERROR', 'FAILURE'),
		('FAILED', 1, 'ERROR', 'FAILURE'),
		('NODE_FAIL', 1, 'ERROR', 'FAILURE'),
		('OUT_OF_MEMORY', 1, 'ERROR', 'FAILURE'),
		('TIMEOUT', 1, 'ERROR', 'TIMED-OUT'),
		('CANCELLED', 0, 'SUCCESS', 'CANCELED')
	]
)
def test_accounting_terminal_mapping(
		monkeypatch,
		raw_state,
		exit_code,
		exit_status,
		expected):

	client, _ = make_client(
		monkeypatch,
		{
			'errors': [],
			'jobs': [
				accounting_job(
					state=raw_state,
					exit_code=exit_code,
					exit_status=exit_status
				)
			]
		}
	)

	result = client.get_accounting_job_status(18500)

	assert result is not None
	assert result['state'] == expected


@pytest.mark.parametrize(
	'payload',
	[
		{'errors': [{'error_number': 1007}], 'jobs': []},
		{'errors': [], 'jobs': []},
		{'errors': [], 'jobs': [accounting_job(99999)]},
		{'errors': [], 'jobs': [accounting_job(), accounting_job()]},
		{'errors': [], 'jobs': [accounting_job(state='RUNNING')]},
		{'errors': [], 'jobs': [accounting_job(exit_code=None)]},
		{'errors': [], 'jobs': [accounting_job(exit_code=-1)]},
		{'errors': [], 'jobs': [accounting_job(exit_code='0')]},
		{'errors': [], 'jobs': [accounting_job(exit_code=0, exit_status='')]},
		{'errors': [], 'jobs': 'invalid'},
		{'errors': []},
		[]
	]
)
def test_unusable_accounting_reply_returns_none(
		monkeypatch, payload):

	client, _ = make_client(monkeypatch, payload)

	assert client.get_accounting_job_status(18500) is None


def test_accounting_http_failure(monkeypatch):
	client, _ = make_client(
		monkeypatch,
		{'errors': [], 'jobs': [accounting_job()]},
		status_code=503
	)

	assert client.get_accounting_job_status(18500) is None


def test_invalid_job_id_never_calls_rest(monkeypatch):
	client, calls = make_client(
		monkeypatch,
		{'errors': [], 'jobs': [accounting_job()]}
	)

	for invalid_id in ('', '../jobs', '18500/other', -1, True):
		assert client.get_accounting_job_status(invalid_id) is None

	assert calls == []
	
	
@pytest.mark.parametrize(
	'scheme,version,expected',
	[
		(
			'http',
			'v0.0.36',
			'http://localhost:6820/slurm/v0.0.36'
		),
		(
			'https',
			'v0.0.43',
			'https://localhost:6820/slurm/v0.0.43'
		)
	]
)
def test_configurable_slurm_controller_url(
		scheme, version, expected):

	client = slurm_client.SlurmJobManager()
	client.host = 'localhost'
	client.port = 6820
	client.rest_scheme = scheme
	client.api_version = version

	client.set_cluster_url()

	assert client.cluster_url == expected


@pytest.mark.parametrize(
	'version',
	[
		'',
		'latest',
		'0.0.36',
		'v0.0',
		'../v0.0.36',
		'v0.0.36/jobs'
	]
)
def test_invalid_slurm_api_version(version):

	client = slurm_client.SlurmJobManager()
	client.host = 'localhost'
	client.api_version = version

	with pytest.raises(ValueError):
		client.set_cluster_url()


def test_invalid_slurm_rest_scheme():

	client = slurm_client.SlurmJobManager()
	client.host = 'localhost'
	client.rest_scheme = 'ftp'

	with pytest.raises(ValueError):
		client.set_cluster_url()


@pytest.mark.parametrize('port', [0, -1, 65536, '6820'])
def test_invalid_slurm_rest_port(port):

	client = slurm_client.SlurmJobManager()
	client.host = 'localhost'
	client.port = port

	with pytest.raises(ValueError):
		client.set_cluster_url()


def test_configurable_slurm_accounting_url(monkeypatch):

	client, calls = make_client(
		monkeypatch,
		{
			'errors': [],
			'jobs': [accounting_job()]
		}
	)

	client.host = 'cluster.example.org'
	client.port = 443
	client.rest_scheme = 'https'
	client.api_version = 'v0.0.43'
	client.request_timeout = 25

	client.set_cluster_url()

	result = client.get_accounting_job_status(18500)

	assert result is not None
	assert result['state'] == 'SUCCESS'

	assert calls[0]['url'] == (
		'https://cluster.example.org:443/'
		'slurmdb/v0.0.43/job/18500'
	)

	assert calls[0]['timeout'] == 25


def test_default_slurm_connection_configuration():

	client = slurm_client.SlurmJobManager()

	assert client.api_version == 'v0.0.36'
	assert client.rest_scheme == 'http'
	assert client.request_timeout == 10
	assert client.port == 6820
	assert client.cluster_account == ''
	assert client.cluster_queue == ''	
	
@pytest.mark.parametrize(
	'partition,account',
	[
		('', ''),
		('compute', ''),
		('', 'caesar-project'),
		('compute', 'caesar-project')
	]
)
def test_legacy_slurm_scheduling_options(partition, account):

	client = slurm_client.SlurmJobManager()

	client.username = 'caesar'
	client.cluster_queue = partition
	client.cluster_account = account
	client.cluster_batch_workdir = '/cluster/batchlogs'

	client.app_jobdir = '/storage/jobs'
	client.app_datadir = '/storage/data'
	client.app_modeldir = '/storage/models'

	client.cluster_jobdir = '/cluster/jobs'
	client.cluster_datadir = '/cluster/data'
	client.cluster_modeldir = '/cluster/models'

	payload = client.create_job(
		image='/cluster/containers/test.sif',
		job_args='--inputfile=/storage/data/test.fits',
		inputfile='/storage/data/test.fits',
		job_name='testjob',
		job_outdir='/storage/jobs/testjob',
		job_run_opts={
			'ncores': 2,
			'nproc': 1
		}
	)

	assert payload is not None

	job = json.loads(payload)['job']

	assert job['cpus_per_task'] == 2
	assert job['tasks'] == 1

	if partition:
		assert job['partition'] == partition
	else:
		assert 'partition' not in job

	if account:
		assert job['account'] == account
	else:
		assert 'account' not in job	
