"""Trusted container runtime selection shared by the API and offline worker."""

import os
import posixpath
import re


CONTAINER_EXECUTABLE_ENV = 'CAESAR_CONTAINER_EXECUTABLE'
DEFAULT_CONTAINER_EXECUTABLE = 'singularity'


def clean_absolute_path(value, label):
	"""Validate a cluster path syntactically, without accessing local storage."""
	if (
		not isinstance(value, str)
		or not value.startswith('/')
		or value == '/'
		or value.startswith('//')
		or posixpath.normpath(value) != value
		or any(ord(c) < 32 or ord(c) == 127 for c in value)
	):
		raise ValueError('%s must be a clean absolute path' % label)
	return value


def validate_container_executable(value):
	"""Accept an executable basename or an exact absolute executable path."""
	if not isinstance(value, str) or not value:
		raise ValueError('Missing container executable')
	if value.startswith('/'):
		return clean_absolute_path(value, 'Container executable')
	if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.+-]*', value):
		raise ValueError('Invalid container executable name')
	return value


def container_executable():
	"""Read trusted process configuration, never the scientific job spec."""
	return validate_container_executable(os.environ.get(
		CONTAINER_EXECUTABLE_ENV, DEFAULT_CONTAINER_EXECUTABLE
	))
