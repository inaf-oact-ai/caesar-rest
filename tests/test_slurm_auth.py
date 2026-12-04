"""Regression tests for Slurm token acquisition and process-local renewal."""

import argparse
import base64
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from caesar_rest import slurm_auth as auth


def compact_token(exp, username='caesar'):
	# Synthetic, deliberately unsigned fixture for external claim inspection.
	def segment(value):
		return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip('=')
	return segment({'alg': 'HS256'}) + '.' + segment({'sun': username, 'exp': exp}) + '.c2ln'


@pytest.fixture
def ssh_provider(tmp_path):
	key = tmp_path / 'id_ed25519'
	known_hosts = tmp_path / 'known_hosts'
	key.touch()
	known_hosts.touch()
	return auth.SSHTokenProvider('caesar', 'frontend.example.org', 22, '',
		str(key), str(known_hosts), 15)


def test_ssh_command_and_refresh(monkeypatch, ssh_provider):
	now = [1000]
	calls = []
	monkeypatch.setattr(auth.time, 'time', lambda: now[0])

	def run(command, **kwargs):
		calls.append(command)
		assert kwargs['timeout'] == 15
		assert 'StrictHostKeyChecking=yes' in command
		assert 'BatchMode=yes' in command
		assert command[-1] == 'unset SLURM_JWT; scontrol token lifespan=3600'
		return SimpleNamespace(returncode=0,
			stdout='Welcome\nSLURM_JWT=' + compact_token(now[0] + 3600) + '\n')

	monkeypatch.setattr(auth.subprocess, 'run', run)
	manager = auth.SlurmAuthManager(ssh_provider)
	first = manager.get_token()
	assert manager.get_token() == first
	assert len(calls) == 1
	now[0] += 3481
	assert manager.get_token() != first
	assert len(calls) == 2


@pytest.mark.parametrize('stdout', [
	'bad output', 'SLURM_JWT=invalid',
	'SLURM_JWT=x\nSLURM_JWT=y',
])
def test_ssh_rejects_bad_output(monkeypatch, ssh_provider, stdout):
	monkeypatch.setattr(auth.subprocess, 'run', lambda *a, **k:
		SimpleNamespace(returncode=0, stdout=stdout))
	with pytest.raises(auth.SlurmAuthError):
		auth.SlurmAuthManager(ssh_provider).get_token()


def test_ssh_error_does_not_disclose_output(monkeypatch, ssh_provider):
	monkeypatch.setattr(auth.subprocess, 'run', lambda *a, **k:
		SimpleNamespace(returncode=255, stdout='secret', stderr='secret'))
	with pytest.raises(auth.SlurmAuthError) as err:
		ssh_provider.acquire(3600)
	assert 'secret' not in str(err.value)


def test_ssh_timeout(monkeypatch, ssh_provider):
	def run(*a, **k):
		raise auth.subprocess.TimeoutExpired('ssh', 15, output='secret')
	monkeypatch.setattr(auth.subprocess, 'run', run)
	with pytest.raises(auth.SlurmAuthError, match='timed out'):
		ssh_provider.acquire(3600)


@pytest.mark.parametrize('username,delta', [('other-user', 3600), ('caesar', -1), ('caesar', 30)])
def test_reject_wrong_identity_expired_or_short_token(monkeypatch, ssh_provider, username, delta):
	monkeypatch.setattr(auth.time, 'time', lambda: 1000)
	monkeypatch.setattr(ssh_provider, 'acquire', lambda duration: compact_token(1000 + delta, username))
	with pytest.raises(auth.SlurmAuthError):
		auth.SlurmAuthManager(ssh_provider).get_token()


def test_concurrent_requests_refresh_once(monkeypatch, ssh_provider):
	monkeypatch.setattr(auth.time, 'time', lambda: 1000)
	calls = []
	def acquire(duration):
		calls.append(duration)
		return compact_token(4600)
	monkeypatch.setattr(ssh_provider, 'acquire', acquire)
	manager = auth.SlurmAuthManager(ssh_provider)
	with ThreadPoolExecutor(max_workers=8) as executor:
		tokens = list(executor.map(lambda _: manager.get_token(), range(32)))
	assert len(set(tokens)) == 1
	assert len(calls) == 1


def test_static_file_reloaded_on_expiry(monkeypatch, tmp_path):
	now = [1000]
	monkeypatch.setattr(auth.time, 'time', lambda: now[0])
	path = tmp_path / 'token'
	first = compact_token(1050)
	path.write_text('SLURM_JWT=' + first + '\n')
	manager = auth.SlurmAuthManager(auth.StaticTokenProvider('caesar', str(path)))
	assert manager.get_token() == first  # valid even within the renewal margin
	now[0] = 1051
	with pytest.raises(auth.SlurmAuthError):
		manager.get_token()
	second = compact_token(2000)
	path.write_text(second + '\n')
	assert manager.get_token() == second


def test_local_signing(monkeypatch, tmp_path):
	pytest.importorskip('jwt.jwk')  # repository uses the jwt distribution, not PyJWT
	path = tmp_path / 'jwt.key'
	path.write_bytes(b'\x11' * 32)
	monkeypatch.setattr(auth.time, 'time', lambda: 1000)
	manager = auth.SlurmAuthManager(auth.LocalKeyTokenProvider('caesar', str(path)))
	token = manager.get_token()
	assert manager.inspect()['sun'] == 'caesar'
	assert manager.inspect()['exp'] == 4600
	assert manager.get_token() == token
	manager.token = compact_token(4600)
	assert not manager.is_active()


def test_cli_defaults_and_ssh_without_signing_key(tmp_path):
	parser = argparse.ArgumentParser()
	auth.add_slurm_auth_arguments(parser)
	assert not hasattr(parser.parse_args([]), 'slurm_auth_mode')
	key = tmp_path / 'key'
	known = tmp_path / 'known_hosts'
	key.touch()
	known.touch()
	args = parser.parse_args(['--slurm_ssh_host=frontend',
		'--slurm_ssh_key=' + str(key), '--slurm_ssh_known_hosts=' + str(known)])
	manager = SimpleNamespace(username='caesar', keyfile='')
	auth.configure_slurm_auth(manager, args)
	assert isinstance(auth.build_slurm_auth(manager).provider, auth.SSHTokenProvider)


def test_missing_local_key_and_invalid_margin():
	with pytest.raises(auth.SlurmAuthError):
		auth.LocalKeyTokenProvider('caesar', '')
	with pytest.raises(auth.SlurmAuthError):
		auth.SlurmAuthManager(lifespan=60, refresh_margin=60)



def configured_manager(tmp_path, keyfile='', token_file=''):
	parser = argparse.ArgumentParser()
	auth.add_slurm_auth_arguments(parser)
	key = tmp_path / 'ssh_key'
	known = tmp_path / 'known_hosts'
	key.touch()
	known.touch()
	args = parser.parse_args([
		'--slurm_ssh_host=frontend', '--slurm_ssh_key=' + str(key),
		'--slurm_ssh_known_hosts=' + str(known), '--slurm_token_file=' + token_file
	])
	manager = SimpleNamespace(username='caesar', keyfile=keyfile)
	auth.configure_slurm_auth(manager, args)
	return manager


def test_signing_key_precedes_ssh_and_token_file(monkeypatch, tmp_path):
	# Mock only key-provider construction so selection is tested without jwt.
	class LocalProvider(auth.TokenProvider):
		def __init__(self, username, keyfile):
			super().__init__(username)
			self.keyfile = keyfile
	monkeypatch.setattr(auth, 'LocalKeyTokenProvider', LocalProvider)
	manager = configured_manager(tmp_path, '/configured/jwt.key', '/configured/token')
	assert isinstance(auth.build_slurm_auth(manager).provider, LocalProvider)
	assert manager.auth_mode == 'local_key'


def test_invalid_signing_key_never_falls_back(tmp_path):
	manager = configured_manager(tmp_path, str(tmp_path / 'missing.jwt'))
	with pytest.raises(auth.SlurmAuthError, match='signing key'):
		auth.build_slurm_auth(manager)


def test_automatic_ssh_selection(tmp_path):
	manager = configured_manager(tmp_path)
	assert isinstance(auth.build_slurm_auth(manager).provider, auth.SSHTokenProvider)
	assert manager.auth_mode == 'ssh'


def test_static_token_precedes_ssh_when_no_signing_key(tmp_path):
	path = tmp_path / 'token'
	path.write_text(compact_token(4600))
	manager = configured_manager(tmp_path, token_file=str(path))
	assert isinstance(auth.build_slurm_auth(manager).provider, auth.StaticTokenProvider)
	assert manager.auth_mode == 'static_token'


def test_no_credentials_fails():
	parser = argparse.ArgumentParser()
	auth.add_slurm_auth_arguments(parser)
	manager = SimpleNamespace(username='caesar', keyfile='')
	auth.configure_slurm_auth(manager, parser.parse_args([]))
	with pytest.raises(auth.SlurmAuthError):
		auth.build_slurm_auth(manager)
