"""Regression tests for OXKAT stage-specific scientific QA artifact registration."""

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


@pytest.mark.parametrize('stage', ['1GC', 'FLAG', '2GC'])
def test_scientific_qa_is_an_optional_stage_artifact(stage):
	"""Expose scientific QA without making it a technical requirement."""
	contract = _contract(stage)
	spec = contract['scientific_qa']

	assert spec['path'] == 'scientific_qa.json'
	assert spec['type'] == 'application/json'
	assert spec['role'] == 'diagnostic'
	assert spec['parser'] == 'json'
	assert spec['required'] is False


def test_scientific_qa_contract_is_stage_scoped():
	"""Do not modify the output requirements for GET_INFO."""
	assert 'scientific_qa' not in _contract('GET_INFO')


@pytest.mark.parametrize('stage', ['1GC', 'FLAG', '2GC'])
def test_scientific_qa_report_is_registered(tmp_path, stage):
	"""Discover compact QA through the existing artifact discovery layer."""
	results = _results(tmp_path)

	report = {
		'schema_version': '1.0',
		'producer': {
			'application': 'oxkat',
			'stage': stage,
			'diagnostic_name': 'scientific-qa',
			'diagnostic_version': '1.1',
		},
		'status': 'COMPLETE',
		'summary': {
			'flagged_fraction': 0.25,
		},
	}

	path = results / 'scientific_qa.json'
	path.write_text(json.dumps(report), encoding='utf-8')

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract(stage)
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


@pytest.mark.parametrize('stage', ['1GC', 'FLAG', '2GC'])
@pytest.mark.parametrize('status', ['PARTIAL', 'UNAVAILABLE'])
def test_incomplete_qa_report_remains_a_diagnostic_artifact(tmp_path, stage, status):
	"""Diagnostic coverage does not change artifact registration semantics."""
	results = _results(tmp_path)

	(results / 'scientific_qa.json').write_text(
		json.dumps({
			'schema_version': '1.0',
			'producer': {
				'application': 'oxkat',
				'stage': stage,
			},
			'status': status,
		}),
		encoding='utf-8'
	)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract(stage)
	)

	assert sum(
		artifact['name'] == 'scientific_qa'
		for artifact in artifacts
	) == 1


@pytest.mark.parametrize('stage', ['1GC', 'FLAG', '2GC'])
def test_historical_run_without_scientific_qa_remains_supported(tmp_path, stage):
	"""Preserve compatibility with older OXKAT images and retained outputs."""
	_results(tmp_path)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract(stage)
	)

	names = {artifact['name'] for artifact in artifacts}

	assert 'manifest' in names
	assert 'project_info' in names
	assert 'scientific_qa' not in names



def test_unadvertised_scientific_qa_is_not_registered(tmp_path):
	"""Do not register stage-specific QA outside its advertised contract."""
	results = _results(tmp_path)

	(results / 'scientific_qa.json').write_text(
		'{}', encoding='utf-8'
	)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('GET_INFO')
	)

	assert not any(
		artifact['name'] == 'scientific_qa'
		for artifact in artifacts
	)

def test_qa_report_does_not_expand_diagnostic_directory_members(tmp_path):
	"""Keep 1GC PNG previews inside their original retained directory artifact."""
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


def test_flag_scientific_qa_coexists_with_existing_imaging_contract():
	"""Extend FLAG diagnostics without changing existing scientific products."""
	contract = _contract('FLAG')

	assert 'scientific_qa' in contract
	assert 'image_qa' in contract
	assert 'image_previews' in contract
	assert 'flag_images' in contract
	assert 'flagged_target_measurement_sets' in contract

	assert contract['scientific_qa']['path'] == 'scientific_qa.json'
	assert contract['image_qa']['path'] == 'previews/image_qa.json'

	assert contract['image_previews']['glob'] == (
		'previews/selected/preview_*.png'
	)

	assert contract['flag_images']['kind'] == 'directory'
	assert contract['flagged_target_measurement_sets']['kind'] == 'directory'


def test_flag_scientific_qa_and_imaging_artifacts_are_registered_together(tmp_path):
	"""Discover FLAG quantitative QA and curated previews independently."""
	results = _results(tmp_path)

	# Minimal scientific image and target Measurement Set products.
	images = results / 'IMAGES'
	images.mkdir()
	(images / 'scientific-MFS-image.fits').write_bytes(b'fits')

	target_ms = results / 'measurement_set_target-A.ms'
	target_ms.mkdir()
	(target_ms / 'table.dat').write_bytes(b'synthetic-ms')

	# Retain a detailed imaging catalog and its selected preview files.
	previews = results / 'previews'

	for name in ('all', 'selected', 'logs', 'catalog'):
		(previews / name).mkdir(parents=True)

	image_qa = previews / 'image_qa.json'

	image_qa.write_text(
		json.dumps({
			'schema': 'caesar.oxkat-image-previews.v2',
			'products': [],
			'errors': [],
		}),
		encoding='utf-8'
	)

	for name in ('restored', 'residual', 'mask', 'rms'):
		filename = 'preview_%s__overview.png' % name

		(previews / 'all' / filename).write_bytes(b'png')
		(previews / 'selected' / filename).write_bytes(b'png')

	# An unselected diagnostic must not become an individual artifact.
	(previews / 'all' / 'preview_unselected.png').write_bytes(b'png')

	# Simulate a compacted scientific QA report with complete primary
	# scientific measurements and retained imaging source provenance.
	scientific_qa = results / 'scientific_qa.json'

	scientific_qa.write_text(
		json.dumps({
			'schema_version': '1.0',
			'producer': {
				'application': 'oxkat',
				'stage': 'FLAG',
				'diagnostic_name': 'scientific-qa',
				'diagnostic_version': '1.1',
			},
			'status': 'PARTIAL',
			'coverage': {
				'measurement_sets': 'COMPLETE',
				'imaging': 'COMPLETE',
			},
			'diagnostic_errors': [],
			'provenance': {
				'image_qa': {
					'source': 'image_qa.json',
					'schema': 'caesar.oxkat-image-previews.v2',
				},
			},
			'summary': {
				'measurement_sets': [],
				'imaging': {},
			},
			'report_compaction': {
				'omitted_sections': ['measurement_sets'],
			},
		}),
		encoding='utf-8'
	)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('FLAG')
	)

	by_name = {}

	for artifact in artifacts:
		by_name.setdefault(artifact['name'], []).append(artifact)

	# The compact scientific summary and detailed imaging catalog
	# remain separate diagnostic artifacts.
	assert len(by_name['scientific_qa']) == 1
	assert len(by_name['image_qa']) == 1
	assert len(by_name['image_previews']) == 4

	assert by_name['scientific_qa'][0]['relative_path'] == (
		'results/scientific_qa.json'
	)

	assert by_name['image_qa'][0]['relative_path'] == (
		'results/previews/image_qa.json'
	)

	assert by_name['scientific_qa'][0]['role'] == 'diagnostic'
	assert by_name['image_qa'][0]['role'] == 'diagnostic'

	# The original scientific products retain their directory identities.
	assert len(by_name['flag_images']) == 1
	assert by_name['flag_images'][0]['kind'] == 'directory'

	# Only selected diagnostic PNGs may be individually registered.
	assert all(
		artifact['relative_path'].startswith('results/previews/selected/')
		for artifact in by_name['image_previews']
	)

	assert not any(
		artifact['relative_path'].startswith('results/previews/all/')
		for artifact in artifacts
	)
	
def test_2gc_scientific_qa_coexists_with_existing_scientific_contract():
	"""Extend 2GC diagnostics without changing primary scientific artifacts."""
	contract = _contract('2GC')

	expected = {
		'scientific_qa',
		'image_qa',
		'image_previews',
		'gc2_execution_script',
		'gc2_images',
		'gc2_target_measurement_sets',
		'gc2_gain_tables',
	}

	assert expected.issubset(contract)

	assert contract['scientific_qa']['path'] == 'scientific_qa.json'
	assert contract['scientific_qa']['role'] == 'diagnostic'
	assert contract['scientific_qa']['required'] is False

	assert contract['image_qa']['path'] == 'previews/image_qa.json'
	assert contract['image_previews']['glob'] == 'previews/selected/preview_*.png'

	for name in (
		'gc2_images',
		'gc2_target_measurement_sets',
		'gc2_gain_tables',
	):
		assert contract[name]['kind'] == 'directory'
		assert contract[name]['role'] == 'primary_result'


def test_2gc_qa_and_native_calibration_artifacts_are_registered_together(tmp_path):
	"""Retain native calibration products and quantitative QA independently."""
	results = _results(tmp_path)

	# Construct the primary native calibration directory using the
	# production publication layout introduced in T4-B.2A.
	gain_tables = results / 'GAINTABLES'
	gain_tables.mkdir()

	(gain_tables / 'delaycal_target-A.parmdb').write_bytes(
		b'synthetic primary native calibration database'
	)

	(gain_tables / 'delaycal_target-A.parmdb.skel').write_bytes(
		b'synthetic parameter skeleton'
	)

	cubical = gain_tables / 'delaycal_target-A_timestamp.cc'
	cubical.mkdir()

	(cubical / 'test-BBC-field_0-ddid_None.parmdb').write_bytes(
		b'synthetic suggested BBC corrections'
	)

	(cubical / 'test.stats.pickle').write_bytes(
		b'synthetic solver statistics'
	)

	(cubical / 'test.log').write_text(
		'INFO - main | completed successfully\n',
		encoding='utf-8',
	)

	(cubical / 'test.chi2.antchan.png').write_bytes(b'png')

	# Preserve the existing primary image and target MS artifacts.
	images = results / 'IMAGES'
	images.mkdir()
	(images / 'target-A_pcalmask-MFS-image.fits').write_bytes(b'fits')

	target_ms = results / 'measurement_set_target-A.ms'
	target_ms.mkdir()
	(target_ms / 'table.dat').write_bytes(b'synthetic measurement set')

	# The detailed imaging catalog and selected previews remain
	# independent diagnostic artifacts.
	previews = results / 'previews'

	for name in ('all', 'selected', 'logs', 'catalog'):
		(previews / name).mkdir(parents=True)

	(previews / 'image_qa.json').write_text(
		json.dumps({
			'schema': 'caesar.oxkat-image-previews.v2',
			'products': [],
			'errors': [],
		}),
		encoding='utf-8',
	)

	for family in ('datamask', 'pcalmask'):
		filename = 'preview_target-A_%s__overview.png' % family

		(previews / 'all' / filename).write_bytes(b'png')
		(previews / 'selected' / filename).write_bytes(b'png')

	(previews / 'all' / 'preview_unselected.png').write_bytes(b'png')

	# A complete measurement report may still identify unverified
	# solver convergence or incomplete scientific equivalence.
	scientific_qa = results / 'scientific_qa.json'

	scientific_qa.write_text(
		json.dumps({
			'schema_version': '1.0',
			'producer': {
				'application': 'oxkat',
				'stage': '2GC',
				'diagnostic_name': 'scientific-qa',
				'diagnostic_version': '1.0',
			},
			'status': 'COMPLETE',
			'coverage': {
				'native_parameters': 'COMPLETE',
				'solver_statistics': 'COMPLETE',
				'imaging_comparison': 'PARTIAL',
			},
			'summary': {
				'calibration': {
					'solver_statistics': {
						'chunks': {
							'convergence': {
								'status': 'INCONSISTENT_REPORTED_STATISTICS',
								'verified_convergence_fraction': None,
							},
						},
					},
				},
			},
		}),
		encoding='utf-8',
	)

	artifacts = discover_artifacts(
		str(tmp_path),
		_contract('2GC')
	)

	by_name = {}

	for artifact in artifacts:
		by_name.setdefault(artifact['name'], []).append(artifact)

	assert len(by_name['scientific_qa']) == 1
	assert len(by_name['image_qa']) == 1
	assert len(by_name['image_previews']) == 2

	qa = by_name['scientific_qa'][0]

	assert qa['relative_path'] == 'results/scientific_qa.json'
	assert qa['type'] == 'application/json'
	assert qa['role'] == 'diagnostic'
	assert qa['size_bytes'] == scientific_qa.stat().st_size

	for name in (
		'gc2_gain_tables',
		'gc2_images',
		'gc2_target_measurement_sets',
	):
		assert len(by_name[name]) == 1
		assert by_name[name][0]['kind'] == 'directory'
		assert by_name[name][0]['role'] == 'primary_result'

	gains = by_name['gc2_gain_tables'][0]

	assert gains['relative_path'] == 'results/GAINTABLES'
	assert gains['file_count'] == 6

	# Native calibration directory members must not be automatically
	# expanded into independently registered artifacts.
	assert not any(
		artifact['relative_path'].startswith('results/GAINTABLES/')
		for artifact in artifacts
	)

	# The selected imaging retention policy remains unchanged.
	assert not any(
		artifact['relative_path'].startswith('results/previews/all/')
		for artifact in artifacts
	)

	assert all(
		artifact['relative_path'].startswith('results/previews/selected/')
		for artifact in by_name['image_previews']
	)	
