"""Administrator-controlled Slurm batch environment configuration."""

from dataclasses import dataclass
import re
import shlex

from pipeline_runtime.container_runtime import (
	CONTAINER_EXECUTABLE_ENV,
	DEFAULT_CONTAINER_EXECUTABLE,
	clean_absolute_path,
	validate_container_executable
)


# - Preserve the historical initial Slurm job environment.
BASE_BATCH_PATH = '/bin:/usr/bin/:/usr/local/bin/'
_MODULE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.+/-]*')


def _split(value, separator, label):
	if not isinstance(value, str):
		raise ValueError('%s must be a string' % label)
	if not value:
		return ()
	if any(ord(c) < 32 or ord(c) == 127 for c in value):
		raise ValueError('Invalid %s' % label)
	parts = tuple(part.strip() for part in value.split(separator))
	if any(not part for part in parts):
		raise ValueError('Empty entry in %s' % label)
	return parts


@dataclass(frozen=True)
class SlurmExecutionEnvironment:
	"""Immutable validated deployment settings; paths refer to compute nodes."""

	module_init: str = ''
	module_paths: str = ''
	modules: str = ''
	container_executable: str = DEFAULT_CONTAINER_EXECUTABLE

	def __post_init__(self):
		if not isinstance(self.module_init, str):
			raise ValueError('Invalid Slurm module initialization path')
		if self.module_init:
			clean_absolute_path(self.module_init, 'Slurm module initialization script')
		paths = _split(self.module_paths, ':', 'Slurm module paths')
		modules = _split(self.modules, ',', 'Slurm modules')
		if (paths or modules) and not self.module_init:
			raise ValueError('Slurm modules or module paths require a module initialization script')
		for path in paths:
			clean_absolute_path(path, 'Slurm module search path')
		for name in modules:
			if (
				not _MODULE_NAME.fullmatch(name)
				or any(part in ('', '.', '..') for part in name.split('/'))
			):
				raise ValueError('Invalid Slurm module name')
		validate_container_executable(self.container_executable)

	def preamble(self, fail_fast=True):
		"""Return a shell-safe batch header; module failures stop the job."""
		lines = ['#!/bin/bash']
		if fail_fast or self.module_init:
			lines.append('set -e')
		if self.module_init:
			lines.append('source ' + shlex.quote(self.module_init) + ' || exit 1')
			lines.append('type module >/dev/null 2>&1 || { echo "Slurm module initialization failed" >&2; exit 1; }')
			# module use prepends paths: reverse calls to preserve configured priority.
			for path in reversed(_split(self.module_paths, ':', 'Slurm module paths')):
				lines.append('module use ' + shlex.quote(path) + ' || exit 1')
			for name in _split(self.modules, ',', 'Slurm modules'):
				lines.append('module load ' + shlex.quote(name) + ' || exit 1')
			# Restore errexit even if a site initialization script changed shell options.
			lines.append('set -e')
		if self.module_init or self.container_executable != DEFAULT_CONTAINER_EXECUTABLE:
			lines.append('export %s=%s' % (
				CONTAINER_EXECUTABLE_ENV, shlex.quote(self.container_executable)
			))
		return '\n'.join(lines) + '\n'

	def job_environment(self):
		"""Return a fresh REST job environment, without copying API credentials."""
		return {
			'PATH': BASE_BATCH_PATH,
			CONTAINER_EXECUTABLE_ENV: self.container_executable
		}


def execution_environment(manager):
	"""Read validated scheduler configuration; support older simple adapters."""
	value = getattr(manager, 'execution_environment', None)
	if value is None:
		return SlurmExecutionEnvironment()
	if not isinstance(value, SlurmExecutionEnvironment):
		raise ValueError('Invalid Slurm execution environment configuration')
	return value


def add_slurm_environment_arguments(parser):
	"""Register administrator-only batch environment options."""
	parser.add_argument('--slurm_module_init', default='', help='Absolute cluster module initialization script')
	parser.add_argument('--slurm_module_paths', default='', help='Colon-separated additional module search directories')
	parser.add_argument('--slurm_modules', default='', help='Comma-separated ordered environment modules')
	parser.add_argument('--slurm_container_executable', default=DEFAULT_CONTAINER_EXECUTABLE,
		help='Container runtime executable name or absolute cluster path')


def configure_slurm_environment(manager, args):
	"""Validate deployment options and configure the scheduler before startup."""
	manager.execution_environment = SlurmExecutionEnvironment(
		module_init=args.slurm_module_init,
		module_paths=args.slurm_module_paths,
		modules=args.slurm_modules,
		container_executable=args.slurm_container_executable
	)
	return manager.execution_environment
