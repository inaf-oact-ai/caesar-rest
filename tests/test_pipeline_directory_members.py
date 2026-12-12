"""Tests for owner-scoped retained directory-member access.

Exercise the actual directory retention, manifest verification and
selective retrieval primitives using synthetic scientific products.
"""

import hashlib
import json
import os

from types import SimpleNamespace

import pytest

from flask import Flask

from caesar_rest.pipeline import manager
from caesar_rest.pipeline import routes
from caesar_rest.pipeline.artifacts import directory_members
from caesar_rest.pipeline.artifacts import directory_integrity
from caesar_rest.pipeline.artifacts.directory_retention import (
	copy_directory_artifact
)


class FakeCollection:
	"""Provide an owner-scoped synthetic MongoDB collection."""

	def __init__(self, document):
		self.document = document

	def find_one(self, query):
		"""Return a document only when every requested identity matches."""
		if all(
			self.document.get(key) == value
			for key, value in query.items()
		):
			return self.document

		return None


@pytest.fixture
def retained(tmp_path):
	"""Create an explicitly unselected completed run with retained products."""
	source = tmp_path / 'source'
	source.mkdir()

	(source / 'plot.png').write_bytes(b'synthetic-image')
	(source / 'report.json').write_bytes(b'{"quality":"valid"}')

	(source / 'nested').mkdir()
	(source / 'nested' / 'measurements.txt').write_bytes(b'1.5\n')

	(source / 'empty').mkdir()

	size = (
		len(b'synthetic-image')
		+ len(b'{"quality":"valid"}')
		+ len(b'1.5\n')
	)

	root = tmp_path / 'retained'
	base = root / 'alice' / 'p1' / 'r1'

	base.mkdir(parents=True)

	artifact = {
		'name': 'diagnostics',
		'relative_path': 'results/diagnostics',
		'type': 'application/octet-stream',
		'role': 'diagnostic',
		'kind': 'directory',
		'size_bytes': size,
		'file_count': 3,
		'directory_count': 2
	}

	# Use the actual retention primitive to construct the scientific
	# directory and its corresponding trusted integrity manifest.
	copied = copy_directory_artifact(
		str(source),
		str(base / '0000'),
		artifact
	)

	payload = json.dumps(
		copied['manifest'],
		sort_keys=True,
		separators=(',', ':'),
		ensure_ascii=False
	).encode('utf-8')

	(base / '0000.manifest.json').write_bytes(payload)

	record = {
		'index': 0,
		'kind': 'directory',
		'size_bytes': size,
		'file_count': 3,
		'directory_count': 2,
		'manifest_name': '0000.manifest.json',
		'manifest_sha256': hashlib.sha256(payload).hexdigest()
	}

	pipeline = {
		'owner': 'alice',
		'pipeline_id': 'p1',
		'selections': {}
	}

	run = {
		'owner': 'alice',
		'pipeline_id': 'p1',
		'node_id': 'science',
		'run_id': 'r1',
		'job_id': 'j1',
		'status': 'COMPLETED',
		'artifacts_registered_at': 'now',
		'artifacts': [artifact],
		'retained_artifacts': [record]
	}

	db = SimpleNamespace(
		pipelines=FakeCollection(pipeline),
		pipeline_runs=FakeCollection(run)
	)

	return {
		'db': db,
		'root': str(root),
		'base': base,
		'directory': base / '0000',
		'pipeline': pipeline,
		'run': run,
		'manifest': copied['manifest'],
		'record': record
	}


def list_members(retained, **overrides):
	"""Invoke the real member listing service with synthetic identities."""
	arguments = {
		'db': retained['db'],
		'owner': 'alice',
		'pipeline_id': 'p1',
		'node_id': 'science',
		'run_id': 'r1',
		'index': 0,
		'retention_root': retained['root']
	}

	arguments.update(overrides)

	return directory_members.list_directory_members(**arguments)


def open_member(retained, path='plot.png', **overrides):
	"""Invoke the real member retrieval service."""
	arguments = {
		'db': retained['db'],
		'owner': 'alice',
		'pipeline_id': 'p1',
		'node_id': 'science',
		'run_id': 'r1',
		'index': 0,
		'retention_root': retained['root'],
		'member_path': path
	}

	arguments.update(overrides)

	return directory_members.open_directory_member(**arguments)


def test_list_members_of_completed_unselected_run(retained):
	"""Candidate scientific runs can be inspected before selection."""
	result = list_members(retained)

	assert retained['pipeline']['selections'] == {}

	assert result['pipeline_id'] == 'p1'
	assert result['node_id'] == 'science'
	assert result['run_id'] == 'r1'

	assert result['artifact']['index'] == 0
	assert result['artifact']['kind'] == 'directory'

	assert result['artifact']['manifest_sha256'] == (
		retained['record']['manifest_sha256']
	)

	assert result['manifest_verified'] is True
	assert result['member_contents_verified'] is False

	assert result['total_entries'] == 5
	assert result['returned_entries'] == 5
	assert result['next_offset'] is None

	assert [
		entry['path'] for entry in result['members']
	] == [
		entry['path'] for entry in retained['manifest']['entries']
	]

	assert retained['root'] not in json.dumps(result)
	assert 'storage_path' not in json.dumps(result)
	assert 'manifest_name' not in json.dumps(result)


def test_member_listing_provides_file_identity_and_media_type(retained):
	"""Expose the manifest digest, size and advisory MIME type per file."""
	result = list_members(retained)

	members = {
		member['path']: member
		for member in result['members']
	}

	assert members['plot.png'] == {
		'path': 'plot.png',
		'kind': 'file',
		'size_bytes': len(b'synthetic-image'),
		'sha256': hashlib.sha256(b'synthetic-image').hexdigest(),
		'type': 'image/png'
	}

	assert members['report.json']['type'] == 'application/json'
	assert members['nested/measurements.txt']['type'] == 'text/plain'

	assert members['empty/'] == {
		'path': 'empty/',
		'kind': 'directory'
	}


def test_member_listing_pagination_preserves_manifest_order(retained):
	"""Pagination must neither omit nor duplicate manifest entries."""
	members = []
	offset = 0

	while offset is not None:
		result = list_members(
			retained,
			offset=offset,
			limit=2
		)

		assert result['returned_entries'] <= 2

		members.extend(result['members'])
		offset = result['next_offset']

	assert [
		entry['path'] for entry in members
	] == [
		entry['path'] for entry in retained['manifest']['entries']
	]


def test_empty_page_at_manifest_end(retained):
	"""A listing offset exactly at the end returns an empty page."""
	result = list_members(retained, offset=5)

	assert result['members'] == []
	assert result['returned_entries'] == 0
	assert result['next_offset'] is None


@pytest.mark.parametrize(
	'overrides',
	[
		{'offset': -1},
		{'offset': True},
		{'offset': 6},
		{'limit': 0},
		{'limit': 251},
		{'limit': True}
	]
)
def test_invalid_pagination_is_rejected(retained, overrides):
	"""Reject invalid and excessive listing requests."""
	with pytest.raises(manager.PipelineError) as exc:
		list_members(retained, **overrides)

	assert exc.value.status == 400


def test_listing_payload_budget_is_enforced(retained, monkeypatch):
	"""Bound listing metadata independently of the requested page size."""
	monkeypatch.setattr(
		directory_members,
		'MAX_MEMBER_LIST_BYTES',
		256
	)

	result = list_members(retained)

	assert result['returned_entries'] < result['total_entries']
	assert result['returned_entries'] > 0
	assert result['next_offset'] == result['returned_entries']

	payload = json.dumps(
		result['members'],
		ensure_ascii=True,
		separators=(',', ':')
	).encode('utf-8')

	assert len(payload) <= 256


@pytest.mark.parametrize(
	'path, expected, mime',
	[
		('plot.png', b'synthetic-image', 'image/png'),
		('report.json', b'{"quality":"valid"}', 'application/json'),
		('nested/measurements.txt', b'1.5\n', 'text/plain')
	]
)
def test_download_verified_member(retained, path, expected, mime):
	"""Return exact verified bytes for root-level and nested members."""
	stream, filename, media_type, metadata = open_member(
		retained,
		path
	)

	with stream:
		assert stream.read() == expected

	assert filename == path.split('/')[-1]
	assert media_type == mime

	assert metadata['manifest_verified'] is True
	assert metadata['member_contents_verified'] is True

	assert metadata['member']['path'] == path
	assert metadata['member']['size_bytes'] == len(expected)

	assert metadata['member']['sha256'] == (
		hashlib.sha256(expected).hexdigest()
	)

	assert metadata['artifact']['manifest_sha256'] == (
		retained['record']['manifest_sha256']
	)

	assert retained['root'] not in json.dumps(metadata)


def test_member_download_returns_verified_snapshot(retained):
	"""Later source changes must not change the returned verified bytes."""
	stream, _, _, _ = open_member(retained)

	# Change the retained file after obtaining the verified snapshot.
	(retained['directory'] / 'plot.png').write_bytes(b'changed-image')

	with stream:
		assert stream.read() == b'synthetic-image'


def test_listing_does_not_open_member_payloads(retained, monkeypatch):
	"""Member discovery is a manifest-only operation."""
	def unexpected_read(*args, **kwargs):
		"""Reject accidental member-content retrieval."""
		pytest.fail('Member payload opened during listing')

	monkeypatch.setattr(
		directory_members,
		'_read_verified_member',
		unexpected_read
	)

	result = list_members(retained)

	assert result['manifest_verified'] is True
	assert result['member_contents_verified'] is False


def test_download_does_not_verify_entire_directory(retained, monkeypatch):
	"""An unrelated damaged member must not require a full-directory scan."""
	def unexpected_verification(*args, **kwargs):
		"""Reject expensive full-directory byte verification."""
		pytest.fail('Full directory verification invoked')

	monkeypatch.setattr(
		directory_integrity,
		'verify_directory_artifact',
		unexpected_verification
	)

	# An unrelated member is now corrupt.
	(retained['directory'] / 'report.json').write_bytes(b'invalid')

	stream, _, _, _ = open_member(retained, 'plot.png')

	with stream:
		assert stream.read() == b'synthetic-image'


@pytest.mark.parametrize(
	'overrides',
	[
		{'owner': 'bob'},
		{'pipeline_id': 'other'},
		{'node_id': 'other'},
		{'run_id': 'other'},
		{'index': 8},
		{'index': -1},
		{'index': True}
	]
)
def test_owner_run_and_artifact_isolation(retained, overrides):
	"""Both access paths must enforce the explicit registered identities."""
	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained, **overrides)

		assert exc.value.status == 404


@pytest.mark.parametrize(
	'path',
	[
		None,
		'',
		'/etc/passwd',
		'../plot.png',
		'nested/../plot.png',
		'nested//measurements.txt',
		'./plot.png',
		'nested\\measurements.txt',
		'plot.png\x00',
		'plot\n.png',
		'plot\r.png',
		'plot\t.png',		
		'empty/',
		'x' * 4097
	]
)
def test_invalid_member_paths_are_rejected(retained, path):
	"""Reject traversal, normalization aliases and invalid file identities."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, path)

	assert exc.value.status == 400


def test_unregistered_physical_file_cannot_be_downloaded(retained):
	"""A file present on disk must also be registered in the manifest."""
	(retained['directory'] / 'unregistered.txt').write_text('private')

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, 'unregistered.txt')

	assert exc.value.status == 404


def test_directory_member_cannot_be_downloaded_as_a_file(retained):
	"""The member endpoint does not expose directory archives."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, 'nested')

	assert exc.value.status == 404


def test_missing_member_returns_gone(retained):
	"""Do not fall back to the original scientific execution workspace."""
	(retained['directory'] / 'plot.png').unlink()

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 410


def test_member_size_mismatch_is_rejected(retained):
	"""Detect retained member size changes."""
	(retained['directory'] / 'plot.png').write_bytes(b'short')

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 409
	assert 'size mismatch' in str(exc.value)


def test_member_checksum_mismatch_is_rejected(retained):
	"""Detect content changes even when the member size is unchanged."""
	original = b'synthetic-image'

	(retained['directory'] / 'plot.png').write_bytes(
		b'x' * len(original)
	)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 409
	assert 'checksum mismatch' in str(exc.value)


def test_symlinked_member_is_rejected(retained, tmp_path):
	"""Do not follow a registered member replaced with a symbolic link."""
	external = tmp_path / 'outside.png'
	external.write_bytes(b'synthetic-image')

	member = retained['directory'] / 'plot.png'
	member.unlink()
	member.symlink_to(external)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 409
	assert str(external) not in str(exc.value)


def test_symlinked_member_parent_is_rejected(retained, tmp_path):
	"""Reject symbolic links in intermediate member path components."""
	external = tmp_path / 'outside'
	external.mkdir()

	(external / 'measurements.txt').write_bytes(b'1.5\n')

	nested = retained['directory'] / 'nested'

	(nested / 'measurements.txt').unlink()
	nested.rmdir()
	nested.symlink_to(external, target_is_directory=True)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, 'nested/measurements.txt')

	assert exc.value.status == 409


def test_special_file_is_rejected_without_blocking(retained):
	"""A retained member replaced with a FIFO must not block retrieval."""
	member = retained['directory'] / 'plot.png'

	member.unlink()
	os.mkfifo(member)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 409


def test_symlinked_directory_root_is_rejected(retained, tmp_path):
	"""The retained artifact root cannot be redirected outside retention."""
	directory = retained['directory']
	directory.rename(tmp_path / 'moved')

	directory.symlink_to(
		tmp_path / 'moved',
		target_is_directory=True
	)

	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained)

		assert exc.value.status == 409


def test_manifest_checksum_mismatch_is_rejected(retained):
	"""Both access paths require a verified trusted manifest."""
	(retained['base'] / '0000.manifest.json').write_bytes(b'{}')

	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained)

		assert exc.value.status == 409
		assert retained['root'] not in str(exc.value)


def test_manifest_symlink_is_rejected(retained, tmp_path):
	"""Do not follow symlinked retained manifest sidecars."""
	sidecar = retained['base'] / '0000.manifest.json'

	external = tmp_path / 'outside.json'
	external.write_bytes(sidecar.read_bytes())

	sidecar.unlink()
	sidecar.symlink_to(external)

	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained)

		assert exc.value.status == 409


@pytest.mark.parametrize(
	'field, value',
	[
		('status', 'RUNNING'),
		('status', 'FAILED'),
		('artifacts_registered_at', None),
		('retained_artifacts', None),
		('retained_artifacts', [])
	]
)
def test_run_must_be_completed_and_retained(retained, field, value):
	"""Readiness is mandatory even though preferred-run selection is not."""
	retained['run'][field] = value

	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained)

		assert exc.value.status == 409


def test_parent_artifact_must_be_a_directory(retained):
	"""Regular-file artifacts retain their separate access endpoints."""
	retained['run']['artifacts'][0]['kind'] = 'file'

	for operation in (list_members, open_member):
		with pytest.raises(manager.PipelineError) as exc:
			operation(retained)

		assert exc.value.status == 409


def test_inconsistent_retention_metadata_is_rejected(retained):
	"""The retained directory metadata must match its registered artifact."""
	retained['record']['file_count'] += 1

	with pytest.raises(manager.PipelineError) as exc:
		list_members(retained)

	assert exc.value.status == 409


def test_oversized_member_is_rejected_before_payload_read(retained):
	"""Enforce an independent member download budget."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, max_member_bytes=4)

	assert exc.value.status == 413


def test_member_access_does_not_modify_retention_or_registration(retained):
	"""Listing and retrieval must leave the retained inventory unchanged."""
	before_run = json.dumps(retained['run'], sort_keys=True)

	before_manifest = (
		retained['base'] / '0000.manifest.json'
	).read_bytes()

	before_files = sorted(
		str(path.relative_to(retained['base']))
		for path in retained['base'].rglob('*')
	)

	list_members(retained)

	stream, _, _, _ = open_member(retained)
	stream.close()

	assert json.dumps(retained['run'], sort_keys=True) == before_run

	assert (
		retained['base'] / '0000.manifest.json'
	).read_bytes() == before_manifest

	assert sorted(
		str(path.relative_to(retained['base']))
		for path in retained['base'].rglob('*')
	) == before_files


@pytest.fixture
def rest_client(retained, monkeypatch):
	"""Exercise the actual Flask routes with synthetic owner resolution."""
	app = Flask(__name__)

	app.config.update(
		TESTING=True,
		USE_AAI=False,
		PIPELINE_ARTIFACT_RETENTION_ROOT=retained['root']
	)

	monkeypatch.setattr(
		routes,
		'mongo',
		SimpleNamespace(db=retained['db'])
	)

	# Isolate external authentication infrastructure in these tests.
	# Owner-scoped pipeline authorization remains active in the actual
	# directory-member service.
	monkeypatch.setattr(
		routes.utils,
		'get_storage_username',
		lambda: 'alice'
	)

	app.register_blueprint(routes.pipeline_bp)

	return app.test_client()


def artifact_url():
	"""Return the explicit synthetic retained artifact route."""
	return (
		'/caesar/api/v1.0/pipelines/p1/nodes/science'
		'/runs/r1/artifacts/0'
	)


def test_rest_member_listing(rest_client, retained):
	"""Verify the registered HTTP listing endpoint and response contract."""
	response = rest_client.get(
		artifact_url() + '/members',
		query_string={'offset': 0, 'limit': 2}
	)

	assert response.status_code == 200

	result = response.get_json()

	assert result['returned_entries'] == 2
	assert result['next_offset'] == 2
	assert result['manifest_verified'] is True

	assert result['artifact']['manifest_sha256'] == (
		retained['record']['manifest_sha256']
	)

	assert response.headers['Cache-Control'] == 'private, no-store'


def test_rest_member_download(rest_client, retained):
	"""Verify the binary response and canonical integrity headers."""
	response = rest_client.get(
		artifact_url() + '/member',
		query_string={'path': 'nested/measurements.txt'}
	)

	try:
		assert response.status_code == 200
		assert response.data == b'1.5\n'
		assert response.mimetype == 'text/plain'

		assert response.headers['X-Artifact-Manifest-SHA256'] == (
			retained['record']['manifest_sha256']
		)

		assert response.headers['X-Artifact-Member-SHA256'] == (
			hashlib.sha256(b'1.5\n').hexdigest()
		)

		assert response.headers['X-Artifact-Member-Size'] == '4'
		assert response.headers['X-Content-Type-Options'] == 'nosniff'
		assert response.headers['Cache-Control'] == 'private, no-store'

		assert 'attachment' in response.headers['Content-Disposition']
		assert 'measurements.txt' in response.headers['Content-Disposition']

	finally:
		response.close()


@pytest.mark.parametrize(
	'suffix',
	[
		'/members?limit=-1',
		'/members?limit=251',
		'/members?offset=0&offset=1',
		'/members?limit=abc',
		'/member',
		'/member?path=plot.png&path=report.json',
		'/member?path=../plot.png'
	]
)
def test_rest_rejects_malformed_query_parameters(rest_client, suffix):
	"""The REST layer must reject ambiguous and invalid query arguments."""
	response = rest_client.get(artifact_url() + suffix)

	assert response.status_code == 400


def test_rest_owner_isolation(rest_client, monkeypatch):
	"""Authenticated owner resolution controls both new endpoints."""
	monkeypatch.setattr(
		routes.utils,
		'get_storage_username',
		lambda: 'bob'
	)

	for suffix in (
		'/members',
		'/member?path=plot.png'
	):
		response = rest_client.get(artifact_url() + suffix)

		assert response.status_code == 404
		
def test_large_member_download_uses_disk_backed_snapshot(retained, monkeypatch):
	"""Large-download mode must not allocate an in-memory member snapshot."""

	def unexpected_memory_snapshot(*args, **kwargs):
		"""Reject accidental use of the evidence snapshot implementation."""
		pytest.fail('In-memory snapshot used for a large scientific download')

	monkeypatch.setattr(
		directory_members.io,
		'BytesIO',
		unexpected_memory_snapshot
	)

	stream, filename, mime, metadata = open_member(
		retained,
		large_download=True
	)

	with stream:
		# A real file descriptor establishes that this snapshot is backed
		# by temporary file storage rather than an in-memory buffer.
		assert os.fstat(stream.fileno()).st_size == len(b'synthetic-image')
		assert stream.read() == b'synthetic-image'

	assert filename == 'plot.png'
	assert mime == 'image/png'
	assert metadata['manifest_verified'] is True
	assert metadata['member_contents_verified'] is True


def test_large_member_snapshot_remains_independent_of_source(retained):
	"""Later retained-file changes must not change verified download bytes."""
	stream, _, _, _ = open_member(retained, large_download=True)

	with stream:
		(retained['directory'] / 'plot.png').write_bytes(b'changed-image')

		assert stream.read() == b'synthetic-image'


def test_large_member_download_has_independent_size_budget(retained, monkeypatch):
	"""Only explicit large-download mode may exceed the evidence budget."""
	monkeypatch.setattr(directory_members, 'MAX_MEMBER_BYTES', 4)
	monkeypatch.setattr(directory_members, 'MAX_LARGE_MEMBER_BYTES', 64)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained)

	assert exc.value.status == 413

	stream, _, _, _ = open_member(retained, large_download=True)

	with stream:
		assert stream.read() == b'synthetic-image'


def test_large_member_download_limit_is_enforced(retained):
	"""Large downloads remain subject to a server-side size budget."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, large_download=True, max_member_bytes=4)

	assert exc.value.status == 413


@pytest.mark.parametrize(
	'overrides',
	[
		{'large_download': 'true'},
		{'large_download': 1},
		{'large_download': True, 'max_member_bytes': True},
		{'large_download': True, 'max_member_bytes': 0},
		{'large_download': True, 'max_member_bytes': -1},
		{'large_download': True, 'max_member_bytes': 2 * 1024 * 1024 * 1024}
	]
)
def test_invalid_large_member_download_configuration(retained, overrides):
	"""Reject invalid retrieval modes and excessive server-side budgets."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, **overrides)

	assert exc.value.status == 503


def test_large_member_download_rejects_checksum_mismatch(retained):
	"""Disk-backed delivery must preserve exact member checksum validation."""
	(retained['directory'] / 'plot.png').write_bytes(
		b'x' * len(b'synthetic-image')
	)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, large_download=True)

	assert exc.value.status == 409
	assert 'checksum mismatch' in str(exc.value)


def test_large_member_download_closes_snapshot_on_failure(retained, monkeypatch):
	"""Failed integrity verification must not leak temporary snapshots."""
	original_factory = directory_members.tempfile.TemporaryFile
	snapshots = []

	def capture_snapshot(*args, **kwargs):
		"""Capture temporary stream lifetime for cleanup verification."""
		stream = original_factory(*args, **kwargs)
		snapshots.append(stream)
		return stream

	monkeypatch.setattr(
		directory_members.tempfile,
		'TemporaryFile',
		capture_snapshot
	)

	(retained['directory'] / 'plot.png').write_bytes(
		b'x' * len(b'synthetic-image')
	)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, large_download=True)

	assert exc.value.status == 409
	assert len(snapshots) == 1
	assert snapshots[0].closed is True


def test_large_member_download_storage_failure(retained, monkeypatch):
	"""Temporary storage failures must be reported without leaking paths."""

	def unavailable_storage(*args, **kwargs):
		"""Simulate unavailable temporary download storage."""
		raise OSError('/private/storage unavailable')

	monkeypatch.setattr(
		directory_members.tempfile,
		'TemporaryFile',
		unavailable_storage
	)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, large_download=True)

	assert exc.value.status == 503
	assert '/private/storage' not in str(exc.value)


def test_large_member_download_preserves_owner_isolation(retained):
	"""Large scientific files must not bypass existing owner checks."""
	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, owner='bob', large_download=True)

	assert exc.value.status == 404


def test_large_member_download_rejects_unregistered_files(retained):
	"""Large delivery must remain restricted to exact manifest members."""
	(retained['directory'] / 'unregistered.fits').write_bytes(b'private-data')

	with pytest.raises(manager.PipelineError) as exc:
		open_member(
			retained,
			'unregistered.fits',
			large_download=True
		)

	assert exc.value.status == 404


def test_large_member_download_rejects_symlink(retained, tmp_path):
	"""Disk-backed retrieval must not follow substituted symbolic links."""
	external = tmp_path / 'outside.png'
	external.write_bytes(b'synthetic-image')

	member = retained['directory'] / 'plot.png'
	member.unlink()
	member.symlink_to(external)

	with pytest.raises(manager.PipelineError) as exc:
		open_member(retained, large_download=True)

	assert exc.value.status == 409
	assert str(external) not in str(exc.value)


def test_rest_large_member_download(rest_client, retained):
	"""Verify the explicit large-download HTTP contract."""
	response = rest_client.get(
		artifact_url() + '/member',
		query_string={
			'path': 'plot.png',
			'mode': 'download'
		}
	)

	try:
		assert response.status_code == 200
		assert response.data == b'synthetic-image'
		assert response.content_length == len(b'synthetic-image')

		assert response.headers['X-Artifact-Manifest-SHA256'] == (
			retained['record']['manifest_sha256']
		)

		assert response.headers['X-Artifact-Member-SHA256'] == (
			hashlib.sha256(b'synthetic-image').hexdigest()
		)

		assert response.headers['X-Artifact-Member-Size'] == (
			str(len(b'synthetic-image'))
		)

		assert response.headers['Cache-Control'] == 'private, no-store'
		assert response.headers['X-Content-Type-Options'] == 'nosniff'
		assert 'attachment' in response.headers['Content-Disposition']

	finally:
		response.close()


def test_rest_large_member_download_closes_snapshot(rest_client, monkeypatch):
	"""Closing the HTTP response must release its temporary snapshot."""
	original_factory = directory_members.tempfile.TemporaryFile
	snapshots = []

	def capture_snapshot(*args, **kwargs):
		"""Capture the snapshot allocated by the download endpoint."""
		stream = original_factory(*args, **kwargs)
		snapshots.append(stream)
		return stream

	monkeypatch.setattr(
		directory_members.tempfile,
		'TemporaryFile',
		capture_snapshot
	)

	response = rest_client.get(
		artifact_url() + '/member',
		query_string={
			'path': 'plot.png',
			'mode': 'download'
		},
		buffered=False
	)

	try:
		assert response.status_code == 200
		assert len(snapshots) == 1

	finally:
		response.close()

	assert snapshots[0].closed is True


def test_rest_large_member_download_uses_server_budget(rest_client):
	"""Clients cannot override the configured large-download budget."""
	rest_client.application.config[
		'PIPELINE_ARTIFACT_LARGE_MEMBER_MAX_BYTES'
	] = 4

	response = rest_client.get(
		artifact_url() + '/member',
		query_string={
			'path': 'plot.png',
			'mode': 'download',
			'max_member_bytes': 1000000
		}
	)

	assert response.status_code == 413


@pytest.mark.parametrize(
	'query',
	[
		'path=plot.png&mode=unknown',
		'path=plot.png&mode=',
		'path=plot.png&mode=evidence&mode=download',
		'path=plot.png&mode=download&mode=download'
	]
)
def test_rest_invalid_member_download_mode(rest_client, query):
	"""Reject unsupported and ambiguous HTTP retrieval modes."""
	response = rest_client.get(
		artifact_url() + '/member?' + query
	)

	assert response.status_code == 400
	
def test_disk_backed_member_above_original_evidence_limit(tmp_path):
	"""Verify a real binary snapshot larger than the original 32 MiB limit."""
	base = tmp_path / 'retained'
	directory = base / '0000'
	directory.mkdir(parents=True)

	member = directory / 'large.fits'
	block = b'x' * (1024 * 1024)
	digest = hashlib.sha256()

	# Generate a 33 MiB member without constructing the entire file
	# contents in memory.
	with member.open('wb') as output:
		for _ in range(33):
			output.write(block)
			digest.update(block)

	entry = {
		'path': 'large.fits',
		'kind': 'file',
		'size_bytes': 33 * 1024 * 1024,
		'sha256': digest.hexdigest()
	}

	# The original bounded evidence mode must reject this file.
	with pytest.raises(manager.PipelineError) as exc:
		directory_members._read_verified_member(
			str(base),
			0,
			entry,
			directory_members.MAX_MEMBER_BYTES
		)

	assert exc.value.status == 413

	# Explicit large-download mode must return an exact verified snapshot.
	stream = directory_members._read_verified_member(
		str(base),
		0,
		entry,
		directory_members.MAX_LARGE_MEMBER_BYTES,
		disk_backed=True
	)

	retrieved_digest = hashlib.sha256()
	retrieved_bytes = 0

	with stream:
		assert os.fstat(stream.fileno()).st_size == entry['size_bytes']

		while True:
			chunk = stream.read(1024 * 1024)

			if not chunk:
				break

			retrieved_bytes += len(chunk)
			retrieved_digest.update(chunk)

	assert retrieved_bytes == entry['size_bytes']
	assert retrieved_digest.hexdigest() == entry['sha256']
	
		
