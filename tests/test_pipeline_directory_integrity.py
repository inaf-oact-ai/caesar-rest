import hashlib
import json

import pytest

from caesar_rest.pipeline.artifacts.directory_retention import (
	DirectoryRetentionError, 
	copy_directory_artifact,
)

from caesar_rest.pipeline.artifacts.directory_integrity import (
	DirectoryIntegrityError,
	verify_directory_artifact,
	verify_directory_manifest
)

def build(tmp_path):
	source = tmp_path / 'source.ms'
	source.mkdir()
	(source / 'table.dat').write_bytes(b'hello')
	(source / 'EMPTY').mkdir()
	(source / 'ANTENNA').mkdir()
	(source / 'ANTENNA' / 'data').write_bytes(b'world')
	base = tmp_path / 'retained'
	base.mkdir()
	result = copy_directory_artifact(str(source), str(base / '0000'),
		{'size_bytes': 10, 'file_count': 2, 'directory_count': 2})
	payload = json.dumps(result['manifest'], sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
	(base / '0000.manifest.json').write_bytes(payload)
	record = {'index': 0, 'kind': 'directory', 'manifest_name': '0000.manifest.json',
		'manifest_sha256': hashlib.sha256(payload).hexdigest(), 'size_bytes': 10,
		'file_count': 2, 'directory_count': 2}
	return base, record


def test_valid_directory(tmp_path):
	base, record = build(tmp_path)
	assert verify_directory_artifact(str(base), 0, record)['verified']


def test_modified_same_size_detected(tmp_path):
	base, record = build(tmp_path)
	(base / '0000' / 'table.dat').write_bytes(b'HELLO')
	with pytest.raises(DirectoryIntegrityError, match='mismatch'):
		verify_directory_artifact(str(base), 0, record)


def test_extra_and_missing_files_detected(tmp_path):
	base, record = build(tmp_path)
	(base / '0000' / 'extra').write_bytes(b'x')
	with pytest.raises(DirectoryIntegrityError):
		verify_directory_artifact(str(base), 0, record)
	(base / '0000' / 'extra').unlink()
	(base / '0000' / 'table.dat').unlink()
	with pytest.raises(DirectoryIntegrityError):
		verify_directory_artifact(str(base), 0, record)


def test_corrupt_manifest_detected(tmp_path):
	base, record = build(tmp_path)
	(base / '0000.manifest.json').write_bytes(b'{}')
	with pytest.raises(DirectoryIntegrityError, match='checksum'):
		verify_directory_artifact(str(base), 0, record)


def test_symlink_detected(tmp_path):
	base, record = build(tmp_path)
	(base / '0000' / 'table.dat').unlink()
	(base / '0000' / 'table.dat').symlink_to(base / '0000' / 'ANTENNA' / 'data')
	with pytest.raises(DirectoryIntegrityError):
		verify_directory_artifact(str(base), 0, record)


def test_does_not_replace_existing_target(tmp_path):
	base, _ = build(tmp_path)
	new_source = tmp_path / 'replacement.ms'
	new_source.mkdir()
	(new_source / 'table.dat').write_bytes(b'other')
	with pytest.raises(DirectoryRetentionError, match='already exists'):
		copy_directory_artifact(str(new_source), str(base / '0000'),
			{'size_bytes': 5, 'file_count': 1, 'directory_count': 0})
	assert (base / '0000' / 'table.dat').read_bytes() == b'hello'


def test_rejects_manifest_directory_symlink(tmp_path):
	base, record = build(tmp_path)
	(base / '0000' / 'ANTENNA' / 'data').unlink()
	(base / '0000' / 'ANTENNA').rmdir()
	(base / '0000' / 'ANTENNA').symlink_to(base / '0000' / 'EMPTY')
	with pytest.raises(DirectoryIntegrityError):
		verify_directory_artifact(str(base), 0, record)
		
def test_manifest_verification_default_representation_is_unchanged(tmp_path):
	"""Existing callers must not receive the complete manifest by default."""
	base, record = build(tmp_path)

	result = verify_directory_manifest(str(base), 0, record)

	assert result == {
		'verified': True,
		'index': 0,
		'size_bytes': 10,
		'file_count': 2,
		'directory_count': 2
	}


def test_manifest_verification_returns_verified_entries_when_requested(tmp_path):
	"""Expose only the entries from the integrity-verified manifest."""
	base, record = build(tmp_path)

	result = verify_directory_manifest(
		str(base),
		0,
		record,
		include_entries=True
	)

	expected = json.loads(
		(base / '0000.manifest.json').read_text(encoding='utf-8')
	)

	assert result['verified'] is True
	assert result['manifest_entries'] == expected['entries']


def test_manifest_only_verification_does_not_hash_member_contents(tmp_path):
	"""Manifest discovery must not rehash an entire retained directory."""
	base, record = build(tmp_path)

	# Change one retained member without modifying its registered manifest.
	(base / '0000' / 'table.dat').write_bytes(b'HELLO')

	result = verify_directory_manifest(
		str(base),
		0,
		record,
		include_entries=True
	)

	assert result['verified'] is True

	# Full scientific directory verification remains authoritative
	# for downstream consumption and must detect this modification.
	with pytest.raises(DirectoryIntegrityError):
		verify_directory_artifact(str(base), 0, record)


def test_manifest_verification_enforces_directory_depth(tmp_path):
	"""Reject retained manifests exceeding the configured directory depth."""
	base, record = build(tmp_path)

	manifest_path = base / '0000.manifest.json'
	manifest = json.loads(manifest_path.read_text(encoding='utf-8'))

	# Introduce a structurally valid but excessively deep entry.
	manifest['entries'].append({
		'path': 'ANTENNA/deeper/',
		'kind': 'directory'
	})

	manifest['directory_count'] += 1
	record['directory_count'] += 1

	payload = json.dumps(
		manifest,
		sort_keys=True,
		separators=(',', ':'),
		ensure_ascii=False
	).encode('utf-8')

	manifest_path.write_bytes(payload)
	record['manifest_sha256'] = hashlib.sha256(payload).hexdigest()

	with pytest.raises(
		DirectoryIntegrityError,
		match='Directory manifest depth limit exceeded'
	):
		verify_directory_manifest(
			str(base),
			0,
			record,
			max_depth=1,
			include_entries=True
		)


def test_invalid_manifest_entry_inclusion_setting_is_rejected(tmp_path):
	"""The optional representation flag must be an explicit boolean."""
	base, record = build(tmp_path)

	with pytest.raises(DirectoryIntegrityError):
		verify_directory_manifest(
			str(base),
			0,
			record,
			include_entries='true'
		)
				
