"""Owner-scoped access to individual retained directory artifact members.

Only explicit registered runs and verified directory manifests are used.

This module never scans arbitrary filesystem locations, expands the artifact
registry, modifies retention state or requires preferred-run selection.
"""

import hashlib
import io
import json
import mimetypes
import os
import stat
import tempfile

from caesar_rest.pipeline import manager
from caesar_rest.pipeline.artifacts import access
from caesar_rest.pipeline.artifacts import retention
from caesar_rest.pipeline.artifacts import directory_integrity as integrity
from caesar_rest.pipeline.artifacts.directory_retention import (
	_component,
	_dirflags,
	_open_directory
)


DEFAULT_MEMBER_PAGE_SIZE = 100
MAX_MEMBER_PAGE_SIZE = 250
MAX_MEMBER_LIST_BYTES = 512 * 1024
MAX_MEMBER_BYTES = 32 * 1024 * 1024
# Independent upper bound for explicitly requested large scientific downloads.
# The existing bounded in-memory evidence retrieval limit remains unchanged.
MAX_LARGE_MEMBER_BYTES = 1024 * 1024 * 1024
MAX_MEMBER_PATH_BYTES = 4096


def _validate_member_path(path):
	"""Validate an exact relative file path without normalizing its identity.

	Member paths are logical manifest identities, not arbitrary filesystem
	paths. No URL decoding or path normalization is performed here.
	"""
	if not isinstance(path, str) or not path:
		raise manager.PipelineError('Invalid directory member path', 400)

	# Control characters are not supported by the HTTP member-access
	# contract, including filenames used in attachment headers.
	if any(ord(character) < 32 or ord(character) == 127 for character in path):
		raise manager.PipelineError('Invalid directory member path', 400)

	try:
		path_bytes = path.encode('utf-8')
	except UnicodeError as exc:
		raise manager.PipelineError('Invalid directory member path', 400) from exc

	if len(path_bytes) > MAX_MEMBER_PATH_BYTES:
		raise manager.PipelineError('Directory member path is too long', 400)

	parts = path.split('/')

	try:
		for part in parts:
			_component(part)
	except ValueError as exc:
		raise manager.PipelineError('Invalid directory member path', 400) from exc

	return path


def _member_media_type(path):
	"""Infer an advisory media type from the verified manifest filename.

	Media type inference is not content validation. Consumers must still
	validate supported formats before interpreting scientific evidence.
	"""
	mime, _ = mimetypes.guess_type(path, strict=False)

	return mime or 'application/octet-stream'


def _public_member(entry):
	"""Return public metadata for one verified manifest entry."""
	result = {
		'path': entry['path'],
		'kind': entry['kind']
	}

	if entry['kind'] == 'file':
		result.update({
			'size_bytes': entry['size_bytes'],
			'sha256': entry['sha256'],
			'type': _member_media_type(entry['path'])
		})

	return result


def _load_verified_directory(
	db,
	owner,
	pipeline_id,
	node_id,
	run_id,
	index,
	retention_root,
	*,
	max_entries=100000,
	max_bytes=1024 * 1024 * 1024 * 1024,
	max_depth=16,
	max_manifest_bytes=32 * 1024 * 1024
):
	"""Resolve an explicit retained directory and its verified manifest.

	The supplied database and authenticated owner define the authorization
	boundary. Selection state is deliberately irrelevant to member access.

	Returns the trusted internal retention location, public parent identity
	and verified manifest entries. Internal paths must not be serialized.
	"""
	run = access.get_run(db, owner, pipeline_id, node_id, run_id)

	# Independently verify the identity returned by the owner-scoped
	# database lookup before deriving any retained storage location.
	if (
		run.get('owner') != owner
		or run.get('pipeline_id') != pipeline_id
		or run.get('node_id') != node_id
		or run.get('run_id') != run_id
	):
		raise manager.PipelineError('Pipeline run identity mismatch', 409)

	artifacts = run.get('artifacts')

	if (
		not isinstance(artifacts, list)
		or type(index) is not int
		or index < 0
		or index >= len(artifacts)
	):
		raise manager.PipelineError('Artifact not found', 404)

	# Reuse the existing run readiness semantics. A directory can be
	# inspected before selection, but not before retention is complete.
	readiness = manager.run_readiness(run)

	if not readiness['readiness']['can_consume']:
		raise manager.PipelineError('Run artifacts are not ready', 409)

	artifact = artifacts[index]

	if not isinstance(artifact, dict):
		raise manager.PipelineError('Invalid registered artifact metadata', 409)

	if artifact.get('kind') != 'directory':
		raise manager.PipelineError('Registered artifact is not a directory', 409)

	# Validate the registered logical artifact path independently of
	# the physical retained location.
	access._safe_parts(artifact.get('relative_path'))

	records = run.get('retained_artifacts')

	if not isinstance(records, list) or len(records) != len(artifacts):
		raise manager.PipelineError('Directory artifact is not retained', 409)

	record = records[index]

	if (
		not isinstance(record, dict)
		or not isinstance(record.get('index'), int)
		or isinstance(record.get('index'), bool)
		or record['index'] != index
		or record.get('kind') != 'directory'
	):
		raise manager.PipelineError('Invalid directory retention record', 409)

	# Accept integer subclasses used by MongoDB, but not booleans or
	# floating-point values representing artifact sizes or counts.
	for field in ('size_bytes', 'file_count', 'directory_count'):
		value = artifact.get(field)

		if (
			not isinstance(value, int)
			or isinstance(value, bool)
			or value < 0
			or record.get(field) != value
		):
			raise manager.PipelineError('Directory retention metadata mismatch', 409)

	# Derive the physical location exclusively from trusted retention
	# configuration and the verified owner/pipeline/run identities.
	base = retention.retained_directory(
		retention_root,
		owner,
		pipeline_id,
		run_id
	)

	try:
		verified = integrity.verify_directory_manifest(
			base,
			index,
			record,
			max_entries=max_entries,
			max_bytes=max_bytes,
			max_depth=max_depth,
			max_manifest_bytes=max_manifest_bytes,
			include_entries=True
		)

	except integrity.DirectoryIntegrityError as exc:
		# Never expose filesystem paths or raw storage exceptions.
		raise manager.PipelineError(
			'Retained directory manifest verification failed', 409
		) from exc

	if verified.get('verified') is not True:
		raise manager.PipelineError(
			'Retained directory manifest verification failed', 409
		)

	entries = verified.get('manifest_entries')

	if not isinstance(entries, list):
		raise manager.PipelineError('Verified directory manifest unavailable', 409)

	# Return canonical logical provenance rather than storage paths.
	parent = {
		'pipeline_id': pipeline_id,
		'node_id': node_id,
		'run_id': run_id,
		'artifact': {
			'index': index,
			'name': artifact.get('name'),
			'relative_path': artifact['relative_path'],
			'kind': 'directory',
			'type': artifact.get('type') or 'application/octet-stream',
			'role': artifact.get('role') or 'output',
			'size_bytes': record['size_bytes'],
			'file_count': record['file_count'],
			'directory_count': record['directory_count'],
			'manifest_sha256': record['manifest_sha256']
		}
	}

	return base, parent, entries


def list_directory_members(
	db,
	owner,
	pipeline_id,
	node_id,
	run_id,
	index,
	retention_root,
	*,
	offset=0,
	limit=DEFAULT_MEMBER_PAGE_SIZE,
	**verification_limits
):
	"""List a bounded page of entries from a verified directory manifest.

	This is a metadata operation. Individual member files are not opened
	or hashed, and the result does not establish their current availability.

	The ordering is the original verified manifest ordering.
	"""
	if type(offset) is not int or offset < 0:
		raise manager.PipelineError('Invalid directory member offset', 400)

	if type(limit) is not int or not 1 <= limit <= MAX_MEMBER_PAGE_SIZE:
		raise manager.PipelineError('Invalid directory member page size', 400)

	_, parent, entries = _load_verified_directory(
		db,
		owner,
		pipeline_id,
		node_id,
		run_id,
		index,
		retention_root,
		**verification_limits
	)

	total = len(entries)

	if offset > total:
		raise manager.PipelineError('Directory member offset exceeds manifest size', 400)

	# Bound the serialized member metadata independently of the number
	# of requested entries. Long filenames must not produce an
	# arbitrarily large listing response.
	members = []
	page_bytes = 2

	for entry in entries[offset:offset + limit]:
		member = _public_member(entry)

		member_bytes = len(
			json.dumps(
				member,
				ensure_ascii=True,
				separators=(',', ':')
			).encode('utf-8')
		)

		additional_bytes = member_bytes + (1 if members else 0)

		if page_bytes + additional_bytes > MAX_MEMBER_LIST_BYTES:
			if not members:
				raise manager.PipelineError(
					'Directory member metadata exceeds listing limit', 413
				)

			break

		members.append(member)
		page_bytes += additional_bytes

	next_offset = offset + len(members)

	return {
		**parent,
		'manifest_verified': True,
		'member_contents_verified': False,
		'total_entries': total,
		'offset': offset,
		'limit': limit,
		'returned_entries': len(members),
		'next_offset': next_offset if next_offset < total else None,
		'members': members
	}


def _read_verified_member(base, index, entry, max_member_bytes, *, disk_backed=False):
	"""Read exactly one verified manifest member through safe descriptors.

	The returned seekable snapshot contains exactly the bytes whose size
	and SHA-256 checksum were verified.

	Small scientific evidence products use a bounded in-memory snapshot.
	Explicit large scientific downloads use a temporary disk-backed snapshot
	to avoid allocating memory proportional to the requested file size.

	No descriptor-based file access is performed outside the trusted
	retention tree. All opened source descriptors are closed here.

	The caller owns and must close the returned snapshot.
	"""
	expected_size = entry['size_bytes']

	if expected_size > max_member_bytes:
		raise manager.PipelineError('Directory member exceeds download limit', 413)

	# Derive path components from the verified manifest entry, never
	# directly from a client-supplied path.
	parts = entry['path'].split('/')

	directories = []
	file_fd = None

	try:
		directories.append(_open_directory(base))
		directories.append(os.open('%04d' % index, _dirflags(), dir_fd=directories[-1]))

		for component in parts[:-1]:
			directories.append(os.open(
				_component(component),
				_dirflags(),
				dir_fd=directories[-1]
			))

		flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

		file_fd = os.open(
			_component(parts[-1]),
			flags,
			dir_fd=directories[-1]
		)

		info = os.fstat(file_fd)

		if not stat.S_ISREG(info.st_mode):
			raise manager.PipelineError('Directory member is not a regular file', 409)

		if info.st_size != expected_size:
			raise manager.PipelineError('Directory member size mismatch', 409)

		# Preserve the verified-snapshot contract in both retrieval modes.
		# TemporaryFile provides an automatically cleaned-up private file
		# without a persistent user-visible storage path.
		try:
			snapshot = tempfile.TemporaryFile(mode='w+b') if disk_backed else io.BytesIO()
		except OSError as exc:
			raise manager.PipelineError('Scientific download storage unavailable', 503) from exc

		digest = hashlib.sha256()
		count = 0

		try:
			while True:
				# Read at most one extra byte beyond the expected size
				# to detect a file that grows during retrieval.
				remaining = expected_size - count
				block = os.read(file_fd, min(1024 * 1024, remaining + 1))

				if not block:
					break

				count += len(block)

				if count > expected_size or count > max_member_bytes:
					raise manager.PipelineError('Directory member size mismatch', 409)

				digest.update(block)

				# Keep temporary storage failures separate from scientific
				# source integrity failures.
				try:
					written = snapshot.write(block)

					if written != len(block):
						raise OSError('Incomplete scientific snapshot write')

				except OSError as exc:
					raise manager.PipelineError('Scientific download storage unavailable', 503) from exc

			if count != expected_size or os.fstat(file_fd).st_size != expected_size:
				raise manager.PipelineError('Directory member size mismatch', 409)

			if digest.hexdigest() != entry['sha256']:
				raise manager.PipelineError('Directory member checksum mismatch', 409)

			# Ensure all snapshot bytes are available before delivery.
			try:
				snapshot.flush()
				snapshot.seek(0)
			except OSError as exc:
				raise manager.PipelineError('Scientific download storage unavailable', 503) from exc

			return snapshot

		except BaseException:
			snapshot.close()
			raise

	except FileNotFoundError as exc:
		raise manager.PipelineError('Directory member no longer available', 410) from exc

	except OSError as exc:
		raise manager.PipelineError('Cannot safely open retained directory member', 409) from exc

	except ValueError as exc:
		raise manager.PipelineError('Invalid retained directory member', 409) from exc

	finally:
		if file_fd is not None:
			os.close(file_fd)

		for descriptor in reversed(directories):
			os.close(descriptor)


def open_directory_member(
	db,
	owner,
	pipeline_id,
	node_id,
	run_id,
	index,
	retention_root,
	*,
	member_path,
	max_member_bytes=None,
	large_download=False,
	**verification_limits
):
	"""Return a verified member snapshot and its canonical provenance.

	Returns (binary_stream, filename, media_type, metadata).
	The caller owns and must close the returned stream.

	Only exact file entries in the verified retained directory manifest
	can be opened. Unregistered members and directory entries are rejected.

	The default mode preserves bounded in-memory scientific evidence access.
	Explicit large-download mode uses a disk-backed verified snapshot and
	an independent server-controlled size limit.
	"""
	member_path = _validate_member_path(member_path)

	# Large scientific delivery must be explicitly requested by a trusted
	# caller. Preserve the existing default evidence retrieval semantics.
	if type(large_download) is not bool:
		raise manager.PipelineError('Invalid directory member download mode', 503)

	mode_limit = MAX_LARGE_MEMBER_BYTES if large_download else MAX_MEMBER_BYTES

	if max_member_bytes is None:
		max_member_bytes = mode_limit

	if (
		type(max_member_bytes) is not int
		or not 1 <= max_member_bytes <= mode_limit
	):
		raise manager.PipelineError('Invalid directory member download limit', 503)

	base, parent, entries = _load_verified_directory(
		db,
		owner,
		pipeline_id,
		node_id,
		run_id,
		index,
		retention_root,
		**verification_limits
	)

	# Resolve exactly one logical member from the verified manifest.
	matches = [
		entry
		for entry in entries
		if entry['path'] == member_path
	]

	if not matches:
		raise manager.PipelineError('Directory member not found in manifest', 404)

	if len(matches) != 1:
		raise manager.PipelineError('Directory member identity is ambiguous', 409)

	entry = matches[0]

	if entry['kind'] != 'file':
		raise manager.PipelineError('Requested directory member is not a file', 409)

	# Construct public metadata before opening the member to avoid
	# leaking an allocated stream if metadata construction fails.
	member = _public_member(entry)

	metadata = {
		**parent,
		'manifest_verified': True,
		'member_contents_verified': True,
		'member': member
	}

	filename = entry['path'].split('/')[-1]

	# Both modes share the same source authorization and integrity checks.
	stream = _read_verified_member(
		base,
		index,
		entry,
		max_member_bytes,
		disk_backed=large_download
	)

	return stream, filename, member['type'], metadata
