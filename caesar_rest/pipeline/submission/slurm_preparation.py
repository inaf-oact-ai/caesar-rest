"""Generate an explicitly opt-in, preparation-only Slurm command.

Do NOT enable science execution with this module yet: the staged private input
paths are not passed to application-specific runners by this increment.
"""
import os
import shlex

from caesar_rest.slurm_environment import (
	SlurmExecutionEnvironment,
	execution_environment
)

def preparation_command(spec_path, workspace, runner_path, python_executable='/usr/bin/python3'):
	"""Return a shell-safe CLI command for a trusted spec in one workspace."""
	for label, value in (('spec_path', spec_path), ('workspace', workspace),
	                     ('runner_path', runner_path), ('python_executable', python_executable)):
		if not isinstance(value, str) or not os.path.isabs(value) or '\x00' in value or '\n' in value:
			raise ValueError('%s must be a clean absolute path' % label)
	if os.path.dirname(os.path.normpath(spec_path)) != os.path.normpath(workspace):
		raise ValueError('Spec must be placed in the job workspace')
	return ' '.join(shlex.quote(s) for s in (python_executable, runner_path,
	                                         '--spec', spec_path, '--workspace', workspace))


def preparation_script(
		spec_path,
		workspace,
		runner_path,
		python_executable='/usr/bin/python3',
		batch_environment=None):
	"""Fail closed: preparation-only job; no container execution."""

	if batch_environment is None:
		batch_environment= SlurmExecutionEnvironment()

	if not isinstance(
		batch_environment,
		SlurmExecutionEnvironment
	):
		raise ValueError(
			'Invalid Slurm execution environment configuration'
		)

	return (
		batch_environment.preamble(
			fail_fast=True
		)
		+ preparation_command(
			spec_path,
			workspace,
			runner_path,
			python_executable
		)
		+ '\n'
	)


def build_preparation_job(
		manager,
		job_name,
		spec_path,
		workspace,
		runner_path,
		python_executable='/usr/bin/python3'):
	"""Build a preparation-only Slurm REST job payload."""

	import json

	# - Validate job name
	if (
		not isinstance(job_name, str)
		or not job_name
		or any(
			c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-'
			for c in job_name
		)
	):
		raise ValueError('Invalid job name')

	# - Validate scheduler configuration
	if manager.check_submit_vars() < 0:
		raise ValueError('Slurm manager is not configured')
		
	# - Retrieve validated batch execution environment
	batch_environment= execution_environment(manager)		

	# - Build job properties
	job = {
		'name': job_name,
		'environment': batch_environment.job_environment(),
		'current_working_directory': manager.cluster_batch_workdir,
		'cpus_per_task': 1,
		'tasks': 1
	}

	# - Add optional scheduling properties
	if manager.cluster_queue:
		job['partition'] = manager.cluster_queue

	if manager.cluster_account:
		job['account'] = manager.cluster_account

	# - Build Slurm REST payload
	return json.dumps({
		'script': preparation_script(
			spec_path,
			workspace,
			runner_path,
			python_executable,
			batch_environment=batch_environment
		),
		'job': job
	})
	

