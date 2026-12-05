"""Regression tests for OXKAT 1GC scientific QA artifact registration."""

import json

import pytest

from caesar_rest.app_configurators.oxkat import OxkatAppConfigurator
from caesar_rest.pipeline.artifacts.discovery import (
	discover_artifacts,
	select_output_contract
)


def _contract(stage):
	"""Resolve the existing application output contract for one stage."""
	configurator = OxkatAppConfigurator()

	return select_output_contract(configurator.job_outputs, stage)


def _results(tmp_path):
	"""Create minimal required OXKAT stage outputs."""
	results = tmp_path / 'results'
	results.mkdir()

	(results / 'oxkat_manifest.json').write_text('{}', encoding='utf-8')
	(results / 'project_info.json').write_text('{}', encoding='utf-8')

	return results


def test_scientific_qa_is_an_optional_1gc_artifact():
	"""Expose the diagnostic report without making it a technical requirement."""
	contract = _contract('1GC')
	spec = contract['scientific_qa']

	assert spec['path'] == 'scientific_qa.json'
	assert spec['type'] == 'application/json'
	assert spec['role'] == 'diagnostic'
	assert spec['required'] is False


@pytest.mark.parametrize('stage', ['GET_INFO', 'FLAG', '2GC'])
def test_scientific_qa_contract_is_stage_scoped(stage):
	"""Do not modify output requirements for unrelated processing stages."""
	assert 'scientific_qa' not in _contract(stage)


def test_scientific_qa_report_is_registered(tmp_path):
	"""Discover one compact QA report through existing artifact discovery."""
	results = _results(tmp_path)

	report = {
		'schema_version': '1.0',
		'producer': {
			'application': 'oxkat',
			'stage': '1GC'
		},
		'status': 'COMPLETE',
		'summary': {
			'flagged_fraction': 0.25
		}
	}

	path = results / 'scientific_qa.json'
	path.write_text(json.dumps(report), encoding='utf-8')

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('1GC')
	)

	matches = [
		artifact for artifact in artifacts
		if artifact['name'] == 'scientific_qa'
	]

	assert len(matches) == 1

	artifact = matches[0]

	assert artifact['relative_path'] == 'results/scientific_qa.json'
	assert artifact['type'] == 'application/json'
	assert artifact['role'] == 'diagnostic'
	assert artifact['size_bytes'] == path.stat().st_size


@pytest.mark.parametrize('status', ['PARTIAL', 'UNAVAILABLE'])
def test_incomplete_qa_report_remains_a_diagnostic_artifact(tmp_path, status):
	"""Diagnostic coverage does not change artifact registration semantics."""
	results = _results(tmp_path)

	(results / 'scientific_qa.json').write_text(
		json.dumps({
			'schema_version': '1.0',
			'status': status
		}),
		encoding='utf-8'
	)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('1GC')
	)

	assert sum(
		artifact['name'] == 'scientific_qa'
		for artifact in artifacts
	) == 1


def test_historical_1gc_without_scientific_qa_remains_supported(tmp_path):
	"""Older OXKAT images and historical outputs remain compatible."""
	_results(tmp_path)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('1GC')
	)

	names = {artifact['name'] for artifact in artifacts}

	assert 'manifest' in names
	assert 'project_info' in names
	assert 'scientific_qa' not in names


def test_qa_report_does_not_expand_diagnostic_directory_members(tmp_path):
	"""Keep PNG previews inside their original retained directory artifact."""
	results = _results(tmp_path)

	(results / 'scientific_qa.json').write_text('{}', encoding='utf-8')

	gain_plots = results / 'GAINPLOTS'
	gain_plots.mkdir()

	for index in range(12):
		(gain_plots / ('gain_%d.png' % index)).write_bytes(b'png')

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('1GC')
	)

	plots = [
		artifact for artifact in artifacts
		if artifact['name'] == 'gain_plots'
	]

	assert len(plots) == 1
	assert plots[0]['kind'] == 'directory'
	assert plots[0]['file_count'] == 12

	assert not any(
		artifact['relative_path'].startswith('results/GAINPLOTS/')
		for artifact in artifacts
	)
