"""Offline regression tests for trusted batch runtime configuration."""

import argparse
import os
import subprocess
from types import SimpleNamespace

import pytest

from caesar_rest.slurm_environment import (
	BASE_BATCH_PATH,
	SlurmExecutionEnvironment,
	add_slurm_environment_arguments,
	configure_slurm_environment,
	execution_environment
)
from pipeline_runtime.container_runtime import (
	CONTAINER_EXECUTABLE_ENV,
	container_executable,
	validate_container_executable
)


def test_defaults_preserve_script_header_and_runtime(monkeypatch):
	monkeypatch.delenv(CONTAINER_EXECUTABLE_ENV, raising=False)
	env = SlurmExecutionEnvironment()
	assert env.preamble() == '#!/bin/bash\nset -e\n'
	assert env.preamble(fail_fast=False) == '#!/bin/bash\n'
	assert env.job_environment() == {'PATH': BASE_BATCH_PATH,
		CONTAINER_EXECUTABLE_ENV: 'singularity'}
	assert container_executable() == 'singularity'
	assert execution_environment(SimpleNamespace()) == env


def test_cli_and_remote_paths():
	parser = argparse.ArgumentParser()
	add_slurm_environment_arguments(parser)
	mgr = SimpleNamespace()
	assert configure_slurm_environment(mgr, parser.parse_args([])) == SlurmExecutionEnvironment()
	args = parser.parse_args([
		'--slurm_module_init=/remote/modules.sh',
		'--slurm_module_paths=/remote/first:/remote/second',
		'--slurm_modules=Python-3.12.9,singularity-4.3.1',
		'--slurm_container_executable=/remote/bin/singularity'
	])
	env = configure_slurm_environment(mgr, args)
	assert execution_environment(mgr) is env
	assert env.preamble().index('module use /remote/second') < env.preamble().index('module use /remote/first')
	assert env.preamble().index('module load Python-3.12.9') < env.preamble().index('module load singularity-4.3.1')
	assert env.job_environment()[CONTAINER_EXECUTABLE_ENV] == '/remote/bin/singularity'


@pytest.mark.parametrize('kwargs', [
	{'module_init': 'relative.sh'},
	{'module_init': '/remote/../init.sh'},
	{'module_init': '/remote/init.sh\nexit 0'},
	{'modules': 'Python'},
	{'module_paths': '/remote/modules'},
	{'module_init': '/remote/init.sh', 'module_paths': '/a::/b'},
	{'module_init': '/remote/init.sh', 'module_paths': 'relative'},
	{'module_init': '/remote/init.sh', 'modules': 'Python,,Singularity'},
	{'module_init': '/remote/init.sh', 'modules': 'Python;id'},
	{'module_init': '/remote/init.sh', 'modules': '$(id)'},
	{'module_init': '/remote/init.sh', 'modules': '-bad'},
	{'module_init': '/remote/init.sh', 'modules': 'Python/../other'},
	{'container_executable': ''},
	{'container_executable': 'singularity run'},
	{'container_executable': 'relative/bin/singularity'},
	{'container_executable': '/remote/bin/singularity\nwhoami'},
])
def test_invalid_config(kwargs):
	with pytest.raises(ValueError):
		SlurmExecutionEnvironment(**kwargs)


def test_runtime_selection(monkeypatch):
	monkeypatch.setenv(CONTAINER_EXECUTABLE_ENV, '/remote/bin/apptainer')
	assert container_executable() == '/remote/bin/apptainer'
	assert validate_container_executable('apptainer') == 'apptainer'
	monkeypatch.setenv(CONTAINER_EXECUTABLE_ENV, 'singularity run')
	with pytest.raises(ValueError):
		container_executable()


def _run(script, env):
	return subprocess.run(['/bin/bash', '--noprofile', '--norc'], input=script,
		text=True, capture_output=True, env=env, timeout=10)


def test_real_shell_preamble(tmp_path):
	init = tmp_path / 'module init.sh'
	init.write_text('module() { printf "%s:%s\\n" "$1" "$2"; }\n')
	env = SlurmExecutionEnvironment(str(init), '/first path:/second path',
		'Python/3.12,singularity-4.3.1', '/remote/bin/runtime with spaces')
	result = _run(env.preamble() + 'printf "%s\\n" "$CAESAR_CONTAINER_EXECUTABLE"\n',
		{'PATH': BASE_BATCH_PATH})
	assert result.returncode == 0, result.stderr
	assert result.stdout.splitlines() == ['use:/second path', 'use:/first path',
		'load:Python/3.12', 'load:singularity-4.3.1', '/remote/bin/runtime with spaces']


@pytest.mark.parametrize('init_text,modules,paths', [
	('return 7\n', '', ''),
	('true\n', 'Python', ''),
	('module() { return 7; }\n', 'Python', ''),
	('module() { return 7; }\n', '', '/remote/modules'),
	('set +e\nmodule() { return 7; }\n', 'Python', ''),
])
def test_module_failure_stops_execution(tmp_path, init_text, modules, paths):
	init = tmp_path / 'init.sh'
	init.write_text(init_text)
	env = SlurmExecutionEnvironment(str(init), paths, modules)
	result = _run(env.preamble(fail_fast=False) + 'echo SCIENCE_STARTED\n',
		{'PATH': BASE_BATCH_PATH})
	assert result.returncode != 0
	assert 'SCIENCE_STARTED' not in result.stdout


def test_shell_metacharacters_in_path_are_literal(tmp_path):
	marker = tmp_path / 'injected'
	value = '/remote/bin/runtime;touch ' + str(marker)
	env = SlurmExecutionEnvironment(container_executable=value)
	result = _run(env.preamble() + 'printf "%s" "$CAESAR_CONTAINER_EXECUTABLE"\n',
		env.job_environment())
	assert result.returncode == 0
	assert result.stdout == value
	assert not marker.exists()


def test_job_environment_does_not_inherit_credentials(monkeypatch):
	monkeypatch.setenv('SLURM_JWT', 'secret')
	monkeypatch.setenv('SSH_AUTH_SOCK', '/secret/socket')
	env = SlurmExecutionEnvironment()
	assert set(env.job_environment()) == {'PATH', CONTAINER_EXECUTABLE_ENV}
