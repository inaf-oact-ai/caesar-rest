"""Slurm REST token providers and process-local credential lifecycle.

External JWT claims are inspected for cache scheduling only. The Slurm
server, not this client, authenticates externally issued tokens.
"""

import base64
import json
import os
import re
import subprocess
import threading
import time


class SlurmAuthError(Exception):
	"""Authentication failure; messages must not contain credentials."""


def _readable_file(path, label):
	if not isinstance(path, str) or not path.strip():
		raise SlurmAuthError('Missing ' + label)
	path = os.path.abspath(os.path.expanduser(path))
	if not os.path.isfile(path) or not os.access(path, os.R_OK):
		raise SlurmAuthError('Cannot read ' + label)
	return path


def _positive_int(value, label):
	if type(value) is not int or value <= 0:
		raise SlurmAuthError('Invalid ' + label)
	return value


def _claims(token):
	"""Inspect compact JWT claims without authenticating the signature."""
	try:
		if not isinstance(token, str) or not re.fullmatch(
			r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', token
		):
			raise ValueError()
		part = token.split('.')[1]
		payload = json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
		if not isinstance(payload, dict):
			raise ValueError()
		return payload
	except (ValueError, TypeError, UnicodeError, OverflowError):
		raise SlurmAuthError('Malformed Slurm JWT') from None


def _validate_claims(payload, username, check_time=True):
	if payload.get('sun') != username:
		raise SlurmAuthError('Slurm JWT identity does not match configured user')
	exp = payload.get('exp')
	if type(exp) is not int or exp <= 0:
		raise SlurmAuthError('Slurm JWT has no valid expiration')
	if check_time and exp <= time.time():
		raise SlurmAuthError('Slurm JWT has expired')
	if 'nbf' in payload:
		nbf = payload['nbf']
		if type(nbf) is not int or (check_time and nbf > time.time()):
			raise SlurmAuthError('Slurm JWT is not yet usable')
	return payload


def inspect_token_claims(token, username, check_time=True):
	"""Inspect identity and expiration without verifying the JWT signature."""
	return _validate_claims(_claims(token), username, check_time)


def _extract_token(output, allow_bare=False):
	lines = output.splitlines()
	tokens = [line.strip()[len('SLURM_JWT='):] for line in lines
		if line.strip().startswith('SLURM_JWT=')]
	if len(tokens) == 1:
		return tokens[0]
	if allow_bare and not tokens and len(lines) == 1:
		return lines[0].strip()
	raise SlurmAuthError('Expected exactly one Slurm JWT in provider output')


class TokenProvider:
	"""Common provider interface."""

	proactive_refresh = True
	verifies_signature = False

	def __init__(self, username):
		if not isinstance(username, str) or not username.strip():
			raise SlurmAuthError('Missing Slurm username')
		self.username = username

	def acquire(self, duration):
		raise NotImplementedError

	def inspect(self, token, check_time=True):
		return inspect_token_claims(token, self.username, check_time)


class LocalKeyTokenProvider(TokenProvider):
	"""Legacy HS256 signing using the repository's existing jwt distribution."""

	verifies_signature = True

	def __init__(self, username, keyfile):
		super().__init__(username)
		path = _readable_file(keyfile, 'Slurm signing key')
		try:
			from jwt.jwk import jwk_from_dict
			from jwt.utils import b64encode
			with open(path, 'rb') as stream:
				key = stream.read()
			if not key:
				raise ValueError()
			self.key = jwk_from_dict({'kty': 'oct', 'k': b64encode(key)})
		except Exception:
			raise SlurmAuthError('Cannot load Slurm signing key') from None

	def acquire(self, duration):
		_positive_int(duration, 'Slurm token lifespan')
		try:
			from jwt import JWT
			now = int(time.time())
			return JWT().encode(
				{'exp': now + duration, 'iat': now, 'sun': self.username},
				self.key, alg='HS256'
			)
		except Exception:
			raise SlurmAuthError('Cannot sign Slurm JWT') from None

	def inspect(self, token, check_time=True):
		try:
			from jwt import JWT
			payload = JWT().decode(token, key=self.key, algorithms=['HS256'],
				do_verify=True, do_time_check=False)
		except Exception:
			raise SlurmAuthError('Invalid locally signed Slurm JWT') from None
		return _validate_claims(payload, self.username, check_time)


class StaticTokenProvider(TokenProvider):
	"""Read an externally supplied JWT from a local file; no token issuance."""

	proactive_refresh = False

	def __init__(self, username, token_file):
		super().__init__(username)
		self.token_file = _readable_file(token_file, 'Slurm token file')

	def acquire(self, duration):
		try:
			with open(self.token_file, 'r', encoding='utf-8') as stream:
				return _extract_token(stream.read(), allow_bare=True)
		except (OSError, UnicodeError):
			raise SlurmAuthError('Cannot read Slurm token file') from None


class SSHTokenProvider(TokenProvider):
	"""Obtain a user-scoped JWT via OpenSSH and scontrol token."""

	def __init__(self, username, host, port, ssh_user, keyfile, known_hosts, timeout):
		super().__init__(username)
		ssh_user = ssh_user or username
		if ssh_user != username or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', ssh_user):
			raise SlurmAuthError('SSH and Slurm usernames must match')
		if not isinstance(host, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.:-]*', host):
			raise SlurmAuthError('Invalid Slurm SSH hostname')
		if type(port) is not int or not 1 <= port <= 65535:
			raise SlurmAuthError('Invalid Slurm SSH port')
		self.host = host
		self.port = port
		self.ssh_user = ssh_user
		self.keyfile = _readable_file(keyfile, 'Slurm SSH private key')
		self.known_hosts = _readable_file(known_hosts, 'Slurm SSH known_hosts')
		if any(c.isspace() or c in '\\"' for c in self.known_hosts):
			raise SlurmAuthError('Unsupported whitespace or quoting in known_hosts path')
		self.timeout = _positive_int(timeout, 'Slurm SSH timeout')

	def acquire(self, duration):
		_positive_int(duration, 'Slurm token lifespan')
		command = [
			'ssh', '-F', '/dev/null', '-T',
			'-i', self.keyfile, '-p', str(self.port),
			'-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes',
			'-o', 'StrictHostKeyChecking=yes',
			'-o', 'UserKnownHostsFile=' + self.known_hosts,
			'-o', 'GlobalKnownHostsFile=/dev/null',
			'-o', 'ClearAllForwardings=yes', '-o', 'ForwardAgent=no',
			'-o', 'PasswordAuthentication=no', '-o', 'KbdInteractiveAuthentication=no',
			'-o', 'ConnectTimeout=' + str(self.timeout),
			'-l', self.ssh_user, self.host,
			'unset SLURM_JWT; scontrol token lifespan=' + str(duration)
		]
		try:
			result = subprocess.run(command, capture_output=True, text=True,
				check=False, timeout=self.timeout, stdin=subprocess.DEVNULL)
		except subprocess.TimeoutExpired:
			raise SlurmAuthError('Slurm SSH token request timed out') from None
		except (OSError, UnicodeError):
			raise SlurmAuthError('Cannot execute Slurm SSH token request') from None
		if result.returncode != 0:
			raise SlurmAuthError('Slurm SSH token request failed (exit %d)' % result.returncode)
		return _extract_token(result.stdout)


class SlurmAuthManager:
	"""Process-local, thread-safe JWT cache; no background renewal or disk cache."""

	def __init__(self, provider=None, lifespan=3600, refresh_margin=120):
		self.provider = provider
		self.lifespan = _positive_int(lifespan, 'Slurm token lifespan')
		if type(refresh_margin) is not int or not 0 <= refresh_margin < lifespan:
			raise SlurmAuthError('Slurm refresh margin must be nonnegative and below lifespan')
		self.refresh_margin = refresh_margin
		self.lock = threading.RLock()
		self.token = ''

	def _provider(self):
		if self.provider is None:
			raise SlurmAuthError('Slurm authentication is not initialized')
		return self.provider

	def inspect(self, check_time=True):
		with self.lock:
			return self._provider().inspect(self.token, check_time)

	def time_left(self):
		with self.lock:
			try:
				return self.inspect()['exp'] - time.time()
			except SlurmAuthError:
				return -999

	def is_active(self):
		with self.lock:
			margin = self.refresh_margin if self.provider and self.provider.proactive_refresh else 0
			return self.time_left() > margin

	def refresh(self, duration=None):
		with self.lock:
			provider = self._provider()
			duration = self.lifespan if duration is None else _positive_int(duration, 'Slurm token lifespan')
			token = provider.acquire(duration)
			payload = provider.inspect(token)
			# Reject an already near-expiry issued token instead of requesting one per call.
			if provider.proactive_refresh and payload['exp'] - time.time() <= self.refresh_margin:
				raise SlurmAuthError('Issued Slurm JWT lifetime is below refresh margin')
			self.token = token
			return token

	def get_token(self):
		with self.lock:
			if not self.is_active():
				self.refresh()
			return self.token

	def invalidate(self):
		with self.lock:
			self.token = ''


def add_slurm_auth_arguments(parser):
	"""Register identical authentication options for app and monitor."""
	parser.add_argument('--slurm_token_file', default='', help='Externally issued JWT file')
	parser.add_argument('--slurm_token_lifespan', type=int, default=3600)
	parser.add_argument('--slurm_token_refresh_margin', type=int, default=120)
	parser.add_argument('--slurm_ssh_host', default='')
	parser.add_argument('--slurm_ssh_port', type=int, default=22)
	parser.add_argument('--slurm_ssh_user', default='')
	parser.add_argument('--slurm_ssh_key', default='')
	parser.add_argument('--slurm_ssh_known_hosts', default='~/.ssh/known_hosts')
	parser.add_argument('--slurm_ssh_timeout', type=int, default=15)


def configure_slurm_auth(manager, args):
	"""Copy parsed options into a SlurmJobManager before initialization."""
	manager.token_file = args.slurm_token_file
	manager.token_lifespan = args.slurm_token_lifespan
	manager.token_refresh_margin = args.slurm_token_refresh_margin
	manager.ssh_host = args.slurm_ssh_host
	manager.ssh_port = args.slurm_ssh_port
	manager.ssh_user = args.slurm_ssh_user
	manager.ssh_key = args.slurm_ssh_key
	manager.ssh_known_hosts = args.slurm_ssh_known_hosts
	manager.ssh_timeout = args.slurm_ssh_timeout


def build_slurm_auth(manager):
	"""Select credentials by configuration; never fall back on provider failure."""
	# A nonempty signing-key path always takes precedence. An invalid path
	# must fail explicitly, even when SSH credentials are also configured.
	if manager.keyfile:
		mode = 'local_key'
		provider = LocalKeyTokenProvider(manager.username, manager.keyfile)
	elif manager.token_file:
		mode = 'static_token'
		provider = StaticTokenProvider(manager.username, manager.token_file)
	else:
		mode = 'ssh'
		provider = SSHTokenProvider(manager.username, manager.ssh_host,
			manager.ssh_port, manager.ssh_user, manager.ssh_key,
			manager.ssh_known_hosts, manager.ssh_timeout)
	auth = SlurmAuthManager(provider, manager.token_lifespan, manager.token_refresh_margin)
	manager.auth_mode = mode
	return auth
