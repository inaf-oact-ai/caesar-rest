# Job monitoring service

The CAESAR-REST job monitoring service tracks scientific jobs submitted to the configured execution backend and updates their execution state in MongoDB.

The service runs independently of the REST web application and periodically queries the scheduler for changes in job status. It also synchronizes associated scientific pipeline runs and registers output artifacts when pipeline execution completes successfully.

For multi-stage Pipeline V2 workflows, registered artifacts must subsequently be retained in persistent storage before downstream stages can consume them.

Artifact retention is handled by a dedicated worker running independently of the job monitoring service. This separation prevents potentially long-running artifact copying and integrity verification operations from blocking the monitoring loop. See [Pipeline artifact retention](artifact-retention.md) for the retention lifecycle, worker configuration and storage requirements.

The monitor currently supports Slurm and Kubernetes. **Slurm is the default and recommended backend.** Celery jobs use a different, legacy monitoring mechanism and are not processed by this standalone monitoring service.

Before starting the monitor, ensure that CAESAR-REST is installed, MongoDB is available and the corresponding execution backend is configured. See [Installation](../installation.md), [Deployment prerequisites](prerequisites.md) and [Slurm deployment](slurm.md).

## 1. Start the job monitoring service

The job monitor is installed as `run_jobmonitor.py` in the
selected Python environment.

The monitor must use the same MongoDB database, execution backend,
and scheduler connection settings as the REST application.

For Slurm deployments, the monitor uses the same authentication
subsystem as the REST application and supports:

- Local HS256 JWT signing.
- Externally issued JWT files.
- SSH-based JWT acquisition.

The authentication provider is selected automatically according
to the configured credentials.

The monitor obtains an initial JWT during initialization and
maintains an independent process-local token cache.

For authentication provider selection, credential preparation,
and security requirements, see
[Slurm authentication configuration](slurm.md#slurm-authentication-configuration).

### Slurm with local JWT signing

For a trusted Slurm deployment where the monitor is authorized
to access the cluster signing key, use:

```bash
/opt/caesar-rest/venv/bin/run_jobmonitor.py \
	--job_scheduler=slurm \
	--job_monitoring_period=30 \
	--dbhost=127.0.0.1 \
	--dbport=27017 \
	--dbname=caesardb \
	--slurm_host=SLURM_HOSTNAME \
	--slurm_port=6820 \
	--slurm_api_version=v0.0.36 \
	--slurm_rest_scheme=http \
	--slurm_request_timeout=10 \
	--slurm_user=caesar \
	--slurm_keyfile=/SECURE/PATH/slurm_jwt_hs256.key
```

The signing key must be readable by the service account and
protected against unauthorized access.

Existing deployments using `--slurm_keyfile` do not require
additional authentication configuration.

### Slurm with SSH-based token acquisition

For an external Slurm cluster where the signing key is not
available to CAESAR-REST, use:

```bash
/opt/caesar-rest/venv/bin/run_jobmonitor.py \
	--job_scheduler=slurm \
	--job_monitoring_period=30 \
	--dbhost=127.0.0.1 \
	--dbport=27017 \
	--dbname=caesardb \
	--slurm_host=slurm.cluster.example.org \
	--slurm_port=443 \
	--slurm_api_version=v0.0.37 \
	--slurm_rest_scheme=https \
	--slurm_request_timeout=30 \
	--slurm_user=caesar \
	--slurm_ssh_host=frontend.cluster.example.org \
	--slurm_ssh_port=22 \
	--slurm_ssh_user=caesar \
	--slurm_ssh_key=/home/caesar/.ssh/id_ed25519_slurm \
	--slurm_ssh_known_hosts=/home/caesar/.ssh/known_hosts \
	--slurm_ssh_timeout=15 \
	--slurm_token_lifespan=3600 \
	--slurm_token_refresh_margin=120
```

The monitor connects to the configured SSH frontend to obtain
JWT credentials through `scontrol token`.

It then uses the Slurm REST API for all scheduler and accounting
queries.

Tokens are cached and renewed automatically on demand.

The SSH identity must match the configured Slurm user.
The SSH frontend host key must be verified and recorded in
the configured `known_hosts` file.

Do not specify `--slurm_keyfile` or `--slurm_token_file`
when using SSH authentication.

### Slurm with externally issued JWTs

An externally issued JWT can also be supplied through:

```bash
--slurm_token_file=/SECURE/PATH/slurm.token
```

This option is selected only when no JWT signing key is
specified.

The external token-management mechanism must replace the
file with a valid token before another acquisition is
required.

### Deployment considerations

The examples above use illustrative installation paths,
hostnames, connection parameters, API versions, and
credential locations.

Replace these values with the actual deployment configuration.

The Slurm identity must be authorized to inspect the submitted
jobs and retrieve the accounting information required for
completed job-state recovery.

The monitor must have access to the appropriate authentication
credentials independently of the REST application.

The monitor and REST application do not share an in-memory
JWT cache, even when both services use the same credentials.

The standalone job monitor does not construct or execute
scientific batch scripts.

Consequently, the Slurm batch execution environment options
configured for the REST application must not be passed to
the job monitor:

- `--slurm_module_init`
- `--slurm_module_paths`
- `--slurm_modules`
- `--slurm_container_executable`
- `--pipeline_python_executable`

The monitor continues to use its own application-host Python
environment.

It does not require the Python interpreter, container runtime,
or environment modules installed on the Slurm compute nodes.

See
[Slurm batch execution environment](slurm.md#slurm-batch-execution-environment)
for scientific execution environment configuration.

For HTTPS endpoints, configure trusted CA certificates for
the service processes and retain TLS certificate verification.

### Command-line options

The following options are supported by `apps/run_jobmonitor.py`.

| Option | Description | Default |
| --- | --- | --- |
| `--job_scheduler` | Execution backend: `slurm` or `kubernetes` | `slurm` |
| `--job_monitoring_period` | Polling interval in seconds | `30` |
| `--dbhost` | MongoDB hostname | `localhost` |
| `--dbport` | MongoDB port | `27017` |
| `--dbname` | MongoDB database name | `caesardb` |
| `--slurm_host` | Slurm REST service hostname or IP address | `SLURM_HOST` placeholder |
| `--slurm_port` | Slurm REST service port | `6820` |
| `--slurm_api_version` | Controller and accounting REST API version | `v0.0.36` |
| `--slurm_rest_scheme` | REST transport protocol (`http` or `https`) | `http` |
| `--slurm_request_timeout` | HTTP request timeout in seconds | `10` |
| `--slurm_user` | Slurm identity used by the REST client | `cirasa` |
| `--slurm_keyfile` | Optional HS256 JWT signing key file | Empty |
| `--slurm_token_file` | File containing an externally issued JWT | Empty |
| `--slurm_token_lifespan` | Requested JWT lifespan in seconds | `3600` |
| `--slurm_token_refresh_margin` | Proactive JWT renewal margin in seconds | `120` |
| `--slurm_ssh_host` | SSH frontend hostname or IP address | Empty |
| `--slurm_ssh_port` | SSH frontend port | `22` |
| `--slurm_ssh_user` | SSH login identity; must match the Slurm user | Empty; uses `--slurm_user` |
| `--slurm_ssh_key` | Path to the SSH private key | Empty |
| `--slurm_ssh_known_hosts` | Path to the trusted SSH host-key file | `~/.ssh/known_hosts` |
| `--slurm_ssh_timeout` | SSH connection and token-request timeout in seconds | `15` |
| `--kube_incluster` | Use Kubernetes in-cluster configuration | Disabled |
| `--kube_config` | Kubernetes configuration file | Empty; standard configuration may be used |
| `--kube_cafile` | Kubernetes CA certificate file | Empty |
| `--kube_keyfile` | Kubernetes client private key file | Empty |
| `--kube_certfile` | Kubernetes client certificate file | Empty |
| `--loglevel` | Application log level | `INFO` |
| `--logtofile` | Enable file logging | Disabled |
| `--logdir` | Log directory | `/opt/caesar-rest/logs` |
| `--logfile` | Log filename | `app_logs.json` |
| `--logfile_maxsize` | Rotating log size in MB | `5` |

The Slurm authentication options have the same meaning and
credential precedence as those supported by the REST application.

The SSH configuration is required only when neither a local
JWT signing key nor an externally issued token file is specified.

The token refresh margin applies to providers supporting automatic
token issuance. The externally issued token-file provider reloads
its file when the current token is no longer usable.

See [Slurm authentication configuration](slurm.md#slurm-authentication-configuration)
for the complete authentication lifecycle.

For Slurm deployments, the REST endpoint must support both
controller and accounting queries required for job-status
monitoring and terminal-state recovery.

See [Slurm deployment](slurm.md) for scheduler configuration
and verification procedures.

For Kubernetes deployments, select `--job_scheduler=kubernetes`
and supply the appropriate Kubernetes connection and certificate
options.

The required Python integration and external Kubernetes
infrastructure must be installed and configured separately.

Regardless of the execution backend, persistent pipeline artifact
retention is configured separately through the dedicated
[artifact retention worker](artifact-retention.md).

## 2. Run the monitor with systemd

For a production deployment, run the job monitor as a systemd
service using a dedicated application account.

The recommended deployment uses a Bash launcher to configure
the monitor's command-line options and start the monitoring
process.

This approach keeps scheduler connection and authentication
settings separate from the systemd service definition.

Existing deployments that specify the monitoring executable
and its command-line arguments directly in the systemd
`ExecStart` directive remain supported.

The launcher-based approach described below is recommended
for deployments with more extensive scheduler connection
and authentication configuration.

### Create the job monitor launcher

Create `/opt/caesar-rest/launch_jobmonitor.sh`:

```bash
#!/bin/bash

set -e

# - Python environment
VENV="/opt/caesar-rest/venv"
MONITOR_EXE="$VENV/bin/run_jobmonitor.py"

# - Monitoring configuration
MONITORING_PERIOD=30

# - MongoDB configuration
DB_HOST="127.0.0.1"
DB_PORT=27017
DB_NAME="caesardb"

# - Slurm REST configuration
SLURM_HOST="slurm.cluster.example.org"
SLURM_PORT=443
SLURM_API_VERSION="v0.0.37"
SLURM_REST_SCHEME="https"
SLURM_REQUEST_TIMEOUT=30
SLURM_USER="caesar"

# - SSH token acquisition
SLURM_SSH_HOST="frontend.cluster.example.org"
SLURM_SSH_PORT=22
SLURM_SSH_USER="$SLURM_USER"
SLURM_SSH_KEY="/home/caesar/.ssh/id_ed25519_slurm"
SLURM_SSH_KNOWN_HOSTS="/home/caesar/.ssh/known_hosts"
SLURM_SSH_TIMEOUT=15

# - JWT lifecycle
SLURM_TOKEN_LIFESPAN=3600
SLURM_TOKEN_REFRESH_MARGIN=120

# - Job monitor arguments
ARGS=(
	--job_scheduler=slurm
	--job_monitoring_period="$MONITORING_PERIOD"
	--dbhost="$DB_HOST"
	--dbport="$DB_PORT"
	--dbname="$DB_NAME"
	--slurm_host="$SLURM_HOST"
	--slurm_port="$SLURM_PORT"
	--slurm_api_version="$SLURM_API_VERSION"
	--slurm_rest_scheme="$SLURM_REST_SCHEME"
	--slurm_request_timeout="$SLURM_REQUEST_TIMEOUT"
	--slurm_user="$SLURM_USER"
)

# - Authentication arguments
ARGS+=(
	--slurm_ssh_host="$SLURM_SSH_HOST"
	--slurm_ssh_port="$SLURM_SSH_PORT"
	--slurm_ssh_user="$SLURM_SSH_USER"
	--slurm_ssh_key="$SLURM_SSH_KEY"
	--slurm_ssh_known_hosts="$SLURM_SSH_KNOWN_HOSTS"
	--slurm_ssh_timeout="$SLURM_SSH_TIMEOUT"
	--slurm_token_lifespan="$SLURM_TOKEN_LIFESPAN"
	--slurm_token_refresh_margin="$SLURM_TOKEN_REFRESH_MARGIN"
)

# - Start the job monitor
exec "$MONITOR_EXE" "${ARGS[@]}"
```

The example configures SSH-based JWT acquisition for an external
Slurm cluster.

The Bash argument array preserves the individual command-line
arguments when the monitoring process is started.

For a trusted local Slurm installation, remove the SSH-specific
authentication arguments and replace the authentication block
with:

```bash
# - Local JWT signing
SLURM_KEYFILE="/SECURE/PATH/slurm_jwt_hs256.key"

ARGS+=(
	--slurm_keyfile="$SLURM_KEYFILE"
)
```

For an externally managed JWT, use:

```bash
# - Externally issued JWT
SLURM_TOKEN_FILE="/SECURE/PATH/slurm.token"

ARGS+=(
	--slurm_token_file="$SLURM_TOKEN_FILE"
)
```

Adjust the Slurm connection settings to match the deployment.

Do not combine a nonempty signing-key path with SSH
authentication when SSH is the intended mechanism.

Ensure that the launcher is executable:

```bash
sudo chmod 755 /opt/caesar-rest/launch_jobmonitor.sh
```

The launcher contains credential paths rather than the
authentication credentials themselves. The referenced files
must be protected against unauthorized access.

### Create the systemd service

Create `/etc/systemd/system/caesar-rest-jobmonitor.service`:

```ini
[Unit]
Description=CAESAR-REST job monitoring service
Wants=network-online.target
After=network-online.target mongod.service
ConditionPathExists=/opt/caesar-rest/launch_jobmonitor.sh

[Service]
Type=simple
User=caesar
Group=caesar
WorkingDirectory=/opt/caesar-rest
ExecStart=/opt/caesar-rest/launch_jobmonitor.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Adapt the installation paths and service identity to your
deployment.

The example assumes a local MongoDB instance and access
to a separately configured Slurm REST service.

The service account must be able to read the selected
authentication credentials.

If using an HTTPS endpoint with an institutional CA, configure
the Python CA trust environment for the systemd service as
described in
[Web application in production](web-application.md#5-configure-python-tls-trust-for-oidc).

The `After=` directive establishes startup ordering but does
not guarantee that MongoDB or Slurm is ready.

Similarly, `network-online.target` does not guarantee that
the remote SSH frontend or Slurm REST endpoint is reachable.

When using SSH-based authentication, initial token acquisition
must succeed before the monitoring process can complete
initialization.

Configure suitable startup dependencies, service restart
policies, and availability checks for remote services and
network-mounted storage.

### Start and supervise the service

After creating the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now caesar-rest-jobmonitor.service
sudo systemctl status caesar-rest-jobmonitor.service
```

Inspect the service logs with:

```bash
sudo journalctl -u caesar-rest-jobmonitor.service -n 100 --no-pager
```

Verify that the expected Slurm authentication mode is selected
and that initialization succeeds.

Following subsequent configuration changes, restart the service:

```bash
sudo systemctl restart caesar-rest-jobmonitor.service
```

The monitoring process runs continuously, sleeping for the
configured interval between monitoring cycles.

When using SSH-based authentication, JWT renewal is handled
automatically within the monitoring process. A separate cron
job or token-renewal service is not required.

## 3. Pipeline artifact registration and retention

When the job monitor detects a completed scientific pipeline job, CAESAR-REST synchronizes the corresponding pipeline execution state and attempts to register its output artifacts.

Artifact registration records the outputs needed for subsequent processing, including their metadata and integrity information.

Artifact registration and artifact retention are distinct operations. Registration does not by itself guarantee that artifacts have been copied into persistent retention storage.

### Artifact retention architecture

Artifact registration and retention are intentionally separated from job-status monitoring.

The job monitor is responsible for tracking scientific execution, updating job and pipeline states, and registering output artifacts. Once artifacts have been registered, a dedicated artifact retention worker independently copies and verifies them in persistent storage.

This separation was adopted because artifact retention can involve long-running, blocking filesystem operations, including copying large scientific datasets, computing integrity checksums and promoting directory-based artifacts such as radio-interferometric measurement sets.

Performing these operations synchronously inside the job monitoring loop could delay status updates for other jobs and reduce the responsiveness of the monitoring service.

The architecture therefore separates the two responsibilities:

- **Job monitoring service:** Polls the scheduler, updates MongoDB job and pipeline states, and registers scientific output artifacts.
- **Artifact retention worker:** Processes completed, registered pipeline runs independently, performs artifact copying and integrity verification, and publishes retained outputs for downstream pipeline stages.

The application retains some legacy configuration options and helper functions for automatic retention within the job monitor. However, the current monitoring synchronization path does not invoke synchronous artifact promotion. These options should not be used to configure artifact retention in new deployments.

For production deployments, configure and run the standalone artifact retention worker as described in [Pipeline artifact retention](artifact-retention.md).

The dedicated worker supports persistent artifact storage, configurable retention limits, independent service supervision and explicit retention-state tracking.

Artifact retention failures are handled independently of scientific job execution status. A scientifically completed job can remain completed even when its artifacts are not yet ready for downstream consumption.

## 4. Verify job monitoring

After starting the service, perform the following checks:

1. Confirm that the job monitor systemd unit is active and that
   the monitoring loop is running without repeated initialization
   errors.
2. Verify that the monitor can connect to the intended MongoDB
   database and configured scheduler.
3. For Slurm deployments, confirm that the monitor uses the
   intended REST hostname, API version, transport protocol, and
   authentication provider.
4. Verify that the monitor can authenticate independently of
   the REST application.
5. When using SSH-based authentication, verify successful JWT
   acquisition and continued operation after token renewal.
6. Confirm that signing keys, SSH private keys, and JWT
   credentials are not exposed in the service logs.
7. Submit a small test job through CAESAR-REST and verify that
   its state progresses through the expected scheduler states.
8. Confirm that the job's final state is updated in MongoDB
   after scheduler completion.
9. Verify terminal-state recovery through the Slurm accounting
   API when a completed job is no longer returned by the
   controller.
10. For scientific pipelines, verify that the corresponding
    pipeline run reaches its expected terminal state and that
    successful output artifacts are registered.
11. With the standalone artifact retention worker running,
    verify that registered artifacts are copied and verified
    successfully, reach the expected `READY` state, and
    become available for downstream pipeline stages.

The monitor's polling interval affects how quickly completed
jobs are reflected in MongoDB.

A successful scheduler submission does not by itself validate
job monitoring, artifact registration, or persistent retention.
Verify these operations separately.

For troubleshooting, inspect the job monitor logs and the
corresponding Slurm REST service logs.

If the REST application can authenticate but the monitor
cannot, verify the monitor's connection parameters,
authentication provider, credential paths, operating-system
identity, and TLS trust configuration independently.

See [Slurm deployment](slurm.md) and
[Pipeline artifact retention](artifact-retention.md).

## References

- [CAESAR-REST installation](../installation.md)
- [Deployment prerequisites](prerequisites.md)
- [Slurm deployment](slurm.md)
- [Pipeline artifact retention](artifact-retention.md)
- [Application CLI reference](../reference/cli-options.md)
- [Original README deployment instructions](../archive/ORIGINAL_README.md)
