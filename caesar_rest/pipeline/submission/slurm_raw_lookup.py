"""Read-only raw Slurm REST lookup for exact attempt comments.

Do not confuse a missing job with a rejected submission: active /jobs
may omit completed jobs. Returns None on transport/parsing ambiguity.
"""

import requests


def raw_slurm_jobs(slurm_manager):
	"""Fetch raw records retaining the original job comment."""

	try:
		# - Obtain authentication headers through the Slurm client
		headers= slurm_manager.get_auth_headers()

		if headers is None:
			return None

		# - Build REST endpoint
		url= (
			slurm_manager.cluster_url.rstrip('/')
			+ '/jobs'
		)

		# - Retrieve raw job records
		reply= requests.get(
			url,
			headers=headers,
			timeout=slurm_manager.request_timeout
		)

		if reply.status_code!=200:
			return None

		payload= reply.json()

		if not isinstance(payload, dict):
			return None

		# - Slurm can return HTTP 200 with application-level errors
		if payload.get('errors'):
			return None

		if not isinstance(payload.get('jobs'), list):
			return None

		return payload['jobs']

	except (
		requests.RequestException,
		ValueError,
		TypeError,
		AttributeError
	):
		return None
