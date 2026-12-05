# Slurm deployment

Slurm is the **recommended execution backend** for CAESAR-REST. This guide covers the Slurm cluster services, JWT-enabled `slurmrestd`, and the configuration needed for CAESAR-REST job submission, monitoring, and Pipeline V2 execution.

CAESAR-REST uses the Slurm REST API for job submission, monitoring,
cancellation, and accounting recovery. The REST API version and transport
protocol are configurable, with `v0.0.36` and HTTP as the historical
deployment defaults.

CAESAR-REST supports multiple mechanisms for obtaining Slurm JWT
credentials, including local HS256 signing, externally supplied tokens,
and automatic token acquisition through SSH.

The authentication mechanism is selected automatically according to
the configured credentials. Access to the cluster-wide JWT signing
key is therefore not required when connecting to an external Slurm
installation.

CAESAR-REST also supports configurable Slurm batch execution
environments, including initialization of environment module
systems, additional module search directories, ordered module
loading, and selection of the scientific container runtime
executable.

These capabilities allow scientific jobs to use software installed
on institutional computing clusters without requiring changes to
the default system Python or container runtime.

Execution environment configuration is independent of Slurm REST
authentication and is applied inside the submitted batch job.

Both the controller API and the accounting API must be exposed by
`slurmrestd` using the configured API version to support recovery of
completed job statuses.

CAESAR-REST can communicate with either a local Slurm installation or
a remote computing cluster. The examples below follow the project's
existing deployment and historical cluster notes; adapt package names,
unit paths, users, partition names, authentication settings, and Slurm
configuration to the installed version and distribution.

Although the REST API version is configurable, compatibility with
different Slurm releases depends on their request and response schemas.
Validate the selected API version before using it in production.

A working Slurm deployment needs:

- A Slurm controller (`slurmctld`) and compute daemon(s) (`slurmd`), plus Munge authentication and consistent cluster identities.
- SlurmDBD (`slurmdbd`) with a configured accounting database (typically MariaDB/MySQL). This is **required for the job-accounting recovery described below**.
- The Slurm REST daemon (`slurmrestd`), built/installed with JWT authentication support and the **controller and database OpenAPI plugins**.
- A Slurm user authorized to submit, inspect, and cancel its jobs, a supported mechanism for obtaining JWT credentials, and network access between CAESAR-REST and `slurmrestd`.
- Shared or mapped job, data, model, and (for staged pipelines) retained-artifact paths visible where execution occurs. Scientific container images must be available to the compute nodes.

The Python application is installed separately using the [`slurm` optional dependency group](../installation.md), usually together with `auth` and `server`. MongoDB stores CAESAR-REST job and pipeline metadata; **it is not a substitute for SlurmDBD**.

The installation sections below provide guidance for administrators
provisioning a new Slurm cluster, including Munge authentication,
MariaDB, Slurm accounting, and configuration of the controller,
compute nodes, and REST service.

These are cluster-administration tasks and depend on the operating
system and Slurm release. Consult the corresponding official Slurm
documentation before applying the configuration examples.

Administrators connecting CAESAR-REST to an existing computing
cluster should instead follow the external cluster configuration
described in the next subsection.

After completing the configuration, try these verification commands on appropriate cluster hosts:

```bash
systemctl status munge slurmctld slurmdbd slurmrestd
systemctl status slurmd
munge -n | unmunge
sinfo
scontrol ping
sacctmgr list cluster
```

Not every daemon runs on the same node. In particular, `slurmd` runs on compute nodes, and the SlurmDBD service and REST daemon may be on different machines. 

### Connecting to an existing Slurm cluster

When CAESAR-REST uses an existing institutional or external computing
cluster, it is generally not necessary to install Slurm, Munge,
SlurmDBD, or their supporting database services on the CAESAR-REST host.

These services are managed by the cluster administrator.

The CAESAR-REST administrator should obtain the following information:

- Slurm REST endpoint hostname, port, and transport protocol.
- Supported controller and accounting REST API versions.
- Authorized Slurm execution identity and JWT authentication
  requirements.
- Permitted Slurm partition, accounting account, and resource limits.
- Shared filesystem mount paths, UID/GID compatibility, and access
  permissions.
- Cluster-visible batch working directory.
- Available scientific container runtime, executable paths, and
  scientific container image locations.
- Available Python interpreters suitable for staged scientific
  execution and the standalone Pipeline V2 worker.
- Environment module initialization procedure, available modules,
  and any additional module search directories.
- Applicable cluster usage and storage policies.

When the cluster does not provide access to its JWT signing key,
CAESAR-REST can obtain user-scoped JWT credentials automatically
through an SSH connection to an authorized cluster frontend.

For SSH-based authentication, also obtain:

- The SSH frontend hostname and port.
- Authorization for non-interactive SSH access using a dedicated
  public key.
- The permitted JWT token lifespan.
- Confirmation that the execution user can request its own JWT
  credentials using `scontrol token`.
- Any restrictions on automated token acquisition and renewal.

The SSH frontend and the Slurm REST endpoint do not need to be
hosted on the same machine.

SSH is used exclusively for token acquisition. Job submission,
monitoring, cancellation, and accounting queries continue to use
the Slurm REST API.

See [Slurm authentication configuration](#slurm-authentication-configuration)
for the supported authentication mechanisms and their configuration.

For clusters providing scientific software through environment
modules, see
[Slurm batch execution environment](#slurm-batch-execution-environment)
for configuration of module initialization, software versions,
Python interpreters, and container runtime executables.

The remaining installation instructions in this guide are intended
primarily for administrators provisioning a new Slurm installation.

When connecting to an existing cluster, proceed directly to
[REST endpoint verification](#verify-rest-endpoints) and
[CAESAR-REST configuration](#configure-caesar-rest-for-slurm).

## Slurm pre-installation steps

### Install and configure Munge  

#### Create munge/slurm users

Slurm and Munge require consistent UID and GID across every node in the cluster. For all the nodes, before you install Slurm or Munge:

```bash
export MUNGEUSER=1005
groupadd -g $MUNGEUSER munge
useradd  -m -c "MUNGE Uid 'N' Gid Emporium" -d /var/lib/munge -u $MUNGEUSER -g munge  -s /sbin/nologin munge
export SlurmUSER=1001
groupadd -g $SlurmUSER slurm
useradd  -m -c "Slurm workload manager" -d /var/lib/slurm -u $SlurmUSER -g slurm  -s /bin/bash slurm
```

#### Install Munge for authentication

CentOS

```bash
yum install munge munge-libs munge-devel -y
```

Ubuntu

```bash
sudo apt install munge libmunge2 libmunge-dev
```

#### Create Munge authentication key  

If you don't see a key at `/etc/munge/munge.key`, you should create one manually by running the following command:

```bash
/usr/sbin/create-munge-key
```

#### Set user rights  

CentOS

```bash
chown -R munge: /etc/munge/ /var/log/munge/ /var/lib/munge/ /run/munge/
chmod 0700 /etc/munge/ /var/log/munge/ /var/lib/munge/ /run/munge/
cexec chown -R munge: /etc/munge/ /var/log/munge/ /var/lib/munge/ /run/munge/
cexec chmod 0700 /etc/munge/ /var/log/munge/ /var/lib/munge/ /run/munge/
```

Ubuntu

```bash
sudo chown -R munge: /etc/munge/ /var/log/munge/ /var/lib/munge/ /run/munge/
sudo chmod 0700 /etc/munge/ /var/log/munge/ /var/lib/munge/
sudo chmod 0755 /run/munge/
sudo chmod 0700 /etc/munge/munge.key
sudo chown -R munge: /etc/munge/munge.key
```

#### Enable and Start the munge service  

```bash
sudo systemctl daemon-reload
sudo systemctl enable munge
sudo systemctl restart munge
```

#### Test the installation  

```bash
munge -n | unmunge
```

You should see something like STATUS: SUCCESS. 

### Install and configure MariaDB 

#### Install mariadb

CentOS
```bash
yum install mariadb-server -y
```

Ubuntu
```bash
apt install mariadb-server -y
```

#### Activate and start the mariadb service 

```bash
systemctl enable mariadb
systemctl start mariadb
```

#### Secure mariadb installation 

```bash
mysql_secure_installation
```

#### Modify the innodb configuration 

Setting innodb_lock_wait_timeout,innodb_log_file_size and innodb_buffer_pool_size to larger values than the default is recommended.
To do that, create the file /etc/my.cnf.d/innodb.cnf (Ubuntu: /etc/mysql/conf.d/innodb.cnf) with the following lines:

```ini
[mysqld]
 innodb_buffer_pool_size=1024M
 innodb_log_file_size=64M
 innodb_lock_wait_timeout=900
``` 
 
To implement this change you have to shut down the database and move/remove logfiles:

```bash
systemctl stop mariadb
mv /var/lib/mysql/ib_logfile? /tmp/
systemctl start mariadb
```

> **Warning**: The InnoDB settings shown above are illustrative and should be adjusted to the installed MariaDB version and expected accounting workload. Consult the corresponding MariaDB documentation before changing redo-log parameters. Do not manually remove or relocate InnoDB redo-log files as part of routine configuration changes.

### Create JWT auth key

This subsection is intended for administrators provisioning a new
Slurm installation with HS256 JWT authentication.

When CAESAR-REST connects to an existing cluster using externally
issued JWTs or SSH-based token acquisition, the cluster administrator
retains control of the signing key. It is not necessary to create or
distribute a separate JWT signing key for CAESAR-REST.

Create a JWT HMAC key at `/var/spool/slurmctld/jwt_hs256.key`:   

```bash
sudo dd if=/dev/random of=/var/spool/slurmctld/jwt_hs256.key bs=32 count=1
sudo chown slurm:slurm /var/spool/slurmctld/jwt_hs256.key
sudo chmod 0600 /var/spool/slurmctld/jwt_hs256.key
```

This will be used by both `slurmctld` and `slurmdbd` services. The `AuthAltParameters` configuration parameter (see below) is used to identify the key path. 

> **Security warning:** The JWT HMAC signing key is highly sensitive.
> Anyone possessing it may be able to generate valid Slurm
> authentication tokens for different user identities.
> CAESAR-REST supports local signing through `--slurm_keyfile`, but
> this mechanism should only be used in explicitly trusted
> deployments.
>
> For shared institutional clusters, prefer externally issued JWTs
> or SSH-based token acquisition, which do not require distributing
> the cluster-wide signing key.
>
> Never commit signing keys, SSH private keys, or JWT credentials
> to a repository or expose them in application logs.

See the [official Slurm JWT guide](https://slurm.schedmd.com/jwt.html) for more details.


## Slurm installation

#### Install slurm  

Ubuntu: 

```bash
sudo apt install slurm-wlm slurmctld slurmdbd slurmrestd
```

#### Configure slurm   

Set options in `/etc/slurm/slurm.conf` configuration file:  

```ini 
ClusterName=[CLUSTNAME]
SlurmUser=[USER]
SlurmctldHost=[HOSTNAME]     
SlurmctldPort=6817
SlurmdPort=6818
AuthType=auth/munge
AuthAltTypes=auth/jwt
AuthAltParameters=jwt_key=/var/spool/slurmctld/jwt_hs256.key
StateSaveLocation=/var/spool/slurmctld
SlurmdSpoolDir=/var/spool/slurmd

SwitchType=switch/none
MpiDefault=none
SlurmctldPidFile=/var/run/slurmctld.pid
SlurmdPidFile=/var/run/slurmd.pid
ProctrackType=proctrack/pgid
ReturnToService=0

# TIMERS
SlurmctldTimeout=300
SlurmdTimeout=300
InactiveLimit=0
MinJobAge=300
KillWait=30
Waittime=0

# SCHEDULING
SchedulerType=sched/backfill
SelectType=select/cons_tres
SelectTypeParameters=CR_Core

# LOGGING
SlurmctldDebug=info
SlurmctldLogFile=/var/log/slurm/slurmctld.log
SlurmdDebug=info
SlurmdLogFile=/var/log/slurm/slurmd.log
JobCompType=jobcomp/none

# ACCOUNTING
JobAcctGatherType=jobacct_gather/linux
JobAcctGatherFrequency=30
AccountingStorageType=accounting_storage/slurmdbd
AccountingStorageHost=localhost
#AccountingStorageLoc=
AccountingStoragePass=/var/run/munge/munge.socket.2
AccountingStorageUser=slurm

# COMPUTE NODES
NodeName=[HOST] CPUs=[NCPUs] Sockets=[NSOCKETS] RealMemory=[MEMORY] CoresPerSocket=[NCORES] ThreadsPerCore=[NTHREADS] Procs=1 State=UNKNOWN
PartitionName=normal Nodes=[HOST] Default=YES MaxTime=4320 State=UP
PartitionName=caesar Nodes=[HOST] Default=YES MaxMemPerCPU=10000 MaxTime=12:00:00 State=UP
```

To fill NodeName do:  

```bash
slurmd -C
```

#### Start the services   

```bash
sudo systemctl daemon-reload
sudo systemctl enable slurmd.service
sudo systemctl start slurmd.service
sudo systemctl enable slurmctld.service
sudo systemctl start slurmctld.service
```

### Configure `slurmdbd` accounting 

Slurm job accounting is handled by **SlurmDBD**, not by CAESAR-REST's `run_accounter.py` service. The latter is a separate application service for MongoDB-based usage statistics; see [CAESAR-REST accounting](accounting.md). The cluster must have a working SlurmDBD connection. 


#### Create and configure the slurm_acct_db database 

```bash
mysql -u root -p
```

```mysql
CREATE DATABASE IF NOT EXISTS slurm_acct_db;

CREATE USER 'slurm'@'localhost'
IDENTIFIED BY '<SET_A_STRONG_PASSWORD>';

GRANT ALL PRIVILEGES ON slurm_acct_db.*
TO 'slurm'@'localhost';
```

#### Set options in configuration file `/etc/slurm/slurmdbd.conf`:

```ini
AuthType=auth/munge
AuthAltTypes=auth/jwt
AuthAltParameters=jwt_key=/var/spool/slurmctld/jwt_hs256.key
DbdAddr=localhost
DbdHost=localhost
SlurmUser=slurm
DebugLevel=4
LogFile=/var/log/slurm/slurmdbd.log
PidFile=/var/run/slurmdbd.pid
StorageType=accounting_storage/mysql
StorageHost=localhost
StoragePass=[PASSWORD]
StorageUser=slurm
StorageLoc=slurm_acct_db
```

`localhost` is only correct if SlurmDBD runs on the same host as the component using that setting. 

#### Set file permissions   

```bash
sudo chown slurm:slurm /etc/slurm/slurmdbd.conf
sudo chmod 600 /etc/slurm/slurmdbd.conf
```

#### Enable and start the slurmdbd service   

```bash
sudo systemctl daemon-reload
sudo systemctl enable slurmdbd.service
sudo systemctl start slurmdbd.service
sudo systemctl status slurmdbd.service
```

#### Verify that accounting records are available, for example:

```bash
sacct -j JOB_ID --format=JobID,State,ExitCode
```

Use a real Slurm job ID. The command is an accounting-service check, not a CAESAR-REST API call.

### Configure `slurmrestd` service

The Slurm REST daemon must expose both the controller and accounting APIs
for CAESAR-REST submission, monitoring, cancellation, and accounting
recovery.

The API version must match the version configured in CAESAR-REST through
the `--slurm_api_version` option.

The required endpoint families are:

| Endpoint prefix | Purpose in CAESAR-REST |
| --- | --- |
| `/slurm/<API_VERSION>` | Submit jobs, query jobs from the controller, and cancel jobs |
| `/slurmdb/<API_VERSION>` | Read SlurmDBD accounting records for jobs no longer returned by the controller |

For the historical deployment using REST API `v0.0.36`, these endpoints
are provided by the following plugins:

| Plugin | Endpoint prefix |
| --- | --- |
| `openapi/v0.0.36` | `/slurm/v0.0.36` |
| `openapi/dbv0.0.36` | `/slurmdb/v0.0.36` |

Newer Slurm releases may use different plugin names and configuration
mechanisms. Check the installed daemon's supported plugins, data parsers,
and REST API versions before configuring the service.

The selected API version must be supported by the installed Slurm
release and validated against the CAESAR-REST client.

When connecting CAESAR-REST to an existing institutional computing
cluster, the configuration and administration of `slurmrestd` are
normally handled by the cluster administrator. CAESAR-REST only requires
network access to the authorized REST endpoints and appropriate
authentication credentials.

#### Create a slurmrestd user

`caesar` is the service identity shown in the configuration files below, **not a universal recommendation**. Slurm recommends running `slurmrestd` under a dedicated unprivileged account, not as root or the Slurm service owner. Ensure the chosen account can access the required configuration and authentication facilities. 


#### Set slurmrestd config options inside `/etc/slurm/slurmrestd.conf`, including:

```ini
include /etc/slurm/slurm.conf
AuthType=auth/jwt
```

#### Configure the slurmrestd systemd service

Set slurmrestd service file `slurmrestd.service` under `/etc/systemd/system/`.

The following example illustrates the historical CAESAR-REST deployment
using Slurm REST API `v0.0.36`.

For a new Slurm installation, adapt the service arguments, authentication
plugins, OpenAPI plugins, data parsers, and listening address to the
installed Slurm release.

For an existing computing cluster, use the REST service provided by the
cluster administrator rather than replacing its systemd configuration.


```ini
[Unit]
Description=Slurm REST daemon for CAESAR-REST
After=network.target munge.service slurmctld.service slurmdbd.service
Wants=munge.service slurmctld.service slurmdbd.service
ConditionPathExists=/etc/slurm/slurm.conf

[Service]
Type=simple
User=caesar
Group=caesar
EnvironmentFile=-/etc/sysconfig/slurmrestd
Environment=SLURM_JWT=daemon
ExecStart=/usr/sbin/slurmrestd -f /etc/slurm/slurmrestd.conf -a rest_auth/jwt -s openapi/v0.0.36,openapi/dbv0.0.36 -vvvv 0.0.0.0:6820
ExecReload=/bin/kill -HUP $MAINPID
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Adapt the example above to your installed Slurm package and host.

For site-specific overrides, prefer a systemd drop-in or a unit under
`/etc/systemd/system/` rather than editing a vendor unit in
`/usr/lib/systemd/system/`.

The `Environment=SLURM_JWT=daemon` setting follows Slurm's JWT listening-mode guidance; verify it against the behavior of the deployed release. The `-vvvv` verbosity is inherited from the historical deployment and is appropriate for diagnosis; reduce it for routine production operation.

**Security:** The example listens on all interfaces over HTTP
(`0.0.0.0:6820`) because that matches the historical deployment.

Restrict the listener using the cluster firewall and trusted network,
or bind it to a private interface. Do not expose the raw HTTP listener
publicly.

For remote computing clusters, HTTPS through an appropriately configured
TLS endpoint or reverse proxy is recommended.

CAESAR-REST supports HTTPS through the `--slurm_rest_scheme=https`
option. Standard TLS certificate verification is performed by the HTTP
client. Ensure that the certificate presented by the remote endpoint
is trusted by the CAESAR-REST Python environment.

See [Slurm's REST security guidance](https://slurm.schedmd.com/rest.html)
for further details.

#### Enable and start the slurmrestd service   

```bash
sudo systemctl daemon-reload
sudo systemctl enable slurmrestd.service
sudo systemctl start slurmrestd.service
sudo systemctl status slurmrestd.service
sudo journalctl -u slurmrestd.service -n 100 --no-pager
```

### Verify REST endpoints

Using a valid Slurm JWT for an authorized user, verify both the controller
and accounting APIs from the CAESAR-REST host or another permitted machine.

Configure the connection parameters according to the Slurm deployment:

```bash
SLURM_HOST="SLURM_HOSTNAME"
SLURM_PORT="6820"
SLURM_REST_SCHEME="http"
SLURM_API_VERSION="v0.0.36"
SLURM_USER="caesar"

SLURM_REST_BASE_URL="${SLURM_REST_SCHEME}://${SLURM_HOST}:${SLURM_PORT}"
```

These values illustrate a local Slurm installation using the
historical REST API version.

For an external cluster, use the actual hostname, port, API version,
and transport protocol supplied by the cluster administrator.
Use HTTPS with certificate verification or an equivalently protected
transport approved by the cluster administrator.

Once the connection parameters have been configured, obtain a valid
JWT for the selected Slurm user as described below.

#### Obtain a JWT for manual REST testing

For an existing Slurm installation, log in to an authorized cluster
frontend as the configured Slurm execution user and request a token:

```bash
unset SLURM_JWT

scontrol token lifespan=3600
```

The expected output has the following form:

```text
SLURM_JWT=eyJ...
```

The requested lifespan must comply with the cluster authentication
policies.

If non-interactive SSH access has already been configured, a token
can also be requested directly from the CAESAR-REST host.

The following Bash function illustrates token acquisition using
the same SSH connection settings as the CAESAR-REST authentication
provider:

```bash
SLURM_SSH_HOST="frontend.cluster.example.org"
SLURM_SSH_PORT=22
SLURM_SSH_KEY="$HOME/.ssh/id_ed25519_slurm"
SLURM_SSH_KNOWN_HOSTS="$HOME/.ssh/known_hosts"

get_slurm_jwt() {
	local TOKEN_OUTPUT

	TOKEN_OUTPUT=$(ssh \
		-F /dev/null \
		-T \
		-i "$SLURM_SSH_KEY" \
		-p "$SLURM_SSH_PORT" \
		-o BatchMode=yes \
		-o IdentitiesOnly=yes \
		-o StrictHostKeyChecking=yes \
		-o UserKnownHostsFile="$SLURM_SSH_KNOWN_HOSTS" \
		-o GlobalKnownHostsFile=/dev/null \
		-o ClearAllForwardings=yes \
		-o ForwardAgent=no \
		-o PasswordAuthentication=no \
		-o KbdInteractiveAuthentication=no \
		-o ConnectTimeout=15 \
		"${SLURM_USER}@${SLURM_SSH_HOST}" \
		'unset SLURM_JWT; scontrol token lifespan=3600') || return 1

	if [[ "$TOKEN_OUTPUT" =~ ^SLURM_JWT=([A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)$ ]]; then
		printf '%s' "${BASH_REMATCH[1]}"
	else
		return 1
	fi
}

unset SLURM_JWT

if SLURM_JWT=$(get_slurm_jwt); then
	echo "Slurm JWT acquired"
else
	unset SLURM_JWT
	echo "Slurm JWT acquisition failed" >&2
fi
```

This example expects a single-line token response and checks
its compact JWT structure without exposing the credential.

Do not proceed with the REST requests if token acquisition fails.

Alternatively, an externally generated token can be entered
without recording its value in the shell command history:

```bash
read -r -s -p "Slurm JWT: " SLURM_JWT
echo

SLURM_JWT="${SLURM_JWT#SLURM_JWT=}"
```

Do not print the token or enable shell tracing while handling
authentication credentials.

See [SSH-based token acquisition](#ssh-based-token-acquisition)
for instructions on preparing the SSH credentials.

#### Test the controller and accounting REST APIs

After obtaining a valid JWT, verify the controller endpoint:

```bash
curl --fail-with-body -sS \
  -H "X-SLURM-USER-NAME: ${SLURM_USER}" \
  -H "X-SLURM-USER-TOKEN: ${SLURM_JWT}" \
  "${SLURM_REST_BASE_URL}/slurm/${SLURM_API_VERSION}/jobs"
```

Verify the accounting endpoint:

```bash
curl --fail-with-body -sS \
  -H "X-SLURM-USER-NAME: ${SLURM_USER}" \
  -H "X-SLURM-USER-TOKEN: ${SLURM_JWT}" \
  "${SLURM_REST_BASE_URL}/slurmdb/${SLURM_API_VERSION}/job/JOB_ID"
```

Replace `JOB_ID` with a numeric job ID for which an accounting record
should exist and which the authenticated user is authorized to inspect.

Inspect the JSON `errors` field even on an HTTP 200 response.

If the controller endpoint works but the accounting endpoint does not,
verify that:

- The accounting REST API is available for the configured API version.
- SlurmDBD is running and accounting is enabled.
- JWT authentication to SlurmDBD is configured correctly.
- The authenticated user is authorized to inspect the requested job.

For HTTPS endpoints, verify that the server certificate is trusted
by the client. If the endpoint uses an institutional CA, configure
the appropriate trusted CA certificates as described in
[Web application in production](web-application.md#5-configure-python-tls-trust-for-oidc).

Do not disable TLS certificate verification as a workaround for an
untrusted certificate.

Successful endpoint queries confirm REST connectivity and authentication
but do not, by themselves, establish full compatibility with all
CAESAR-REST submission and monitoring operations.

After completing manual REST tests, remove the token from the
shell environment:

```bash
unset SLURM_JWT
```

For normal CAESAR-REST operation, token acquisition and renewal
are handled by the configured authentication provider. Manual
token generation is not required when using local signing or
SSH-based authentication.

## Configure CAESAR-REST for Slurm

CAESAR-REST selects Slurm by default, but an explicit
`--job_scheduler=slurm` is recommended in deployment scripts.

The Slurm backend can communicate with either a local Slurm installation
or a remote computing cluster.

### Slurm configuration options

The main Slurm application options are:

| Application option | Description | Default |
| --- | --- | --- |
| `--slurm_host` | Slurm REST service hostname or IP address | `localhost` |
| `--slurm_port` | Slurm REST service port | `6820` |
| `--slurm_api_version` | Controller and accounting REST API version | `v0.0.36` |
| `--slurm_rest_scheme` | REST transport protocol (`http` or `https`) | `http` |
| `--slurm_request_timeout` | HTTP request timeout in seconds | `10` |
| `--slurm_user` | Slurm execution identity | `cirasa` |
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
| `--slurm_queue` | Target Slurm partition | Empty |
| `--slurm_account` | Slurm accounting account | Empty |
| `--slurm_module_init` | Absolute cluster-side path to the environment module initialization script | Empty |
| `--slurm_module_paths` | Colon-separated additional module search directories | Empty |
| `--slurm_modules` | Comma-separated environment modules to load in the specified order | Empty |
| `--slurm_container_executable` | Container runtime executable name or absolute cluster-side path | `singularity` |
| `--slurm_batch_workdir` | Cluster-side batch working directory | `/opt/slurm/batchlogs/caesar-rest` |
| `--slurm_jobdir` | Job directory as visible to the cluster | `/mnt/storage/jobs` |
| `--slurm_datadir` | Data directory as visible to the cluster | `/mnt/storage/data` |
| `--slurm_modeldir` | Model directory as visible to the cluster | `/mnt/storage/models` |
| `--slurm_max_cores_per_job` | Configured maximum CPU cores per job | `4` |

See [CLI options](../reference/cli-options.md) for the complete
application configuration interface.

The Slurm integration is implemented in
`caesar_rest/slurm_client.py`, with authentication provider
configuration in `caesar_rest/slurm_auth.py` and batch execution
environment configuration in `caesar_rest/slurm_environment.py`.

The Python interpreter used by staged scientific execution and
the standalone Pipeline V2 worker is configured separately through
`--pipeline_python_executable`.

### REST connection configuration

The Slurm client constructs its controller and accounting REST endpoints
using the configured scheme, hostname, port, and API version:

```text
<SCHEME>://<HOST>:<PORT>/slurm/<API_VERSION>
<SCHEME>://<HOST>:<PORT>/slurmdb/<API_VERSION>
```

For example, a local Slurm deployment using the historical API version
can be configured with:

```bash
--slurm_host=localhost
--slurm_port=6820
--slurm_api_version=v0.0.36
--slurm_rest_scheme=http
--slurm_request_timeout=10
```

A remote computing cluster exposing a secured REST endpoint could
instead be configured with:

```bash
--slurm_host=slurm.cluster.example.org
--slurm_port=443
--slurm_api_version=v0.0.43
--slurm_rest_scheme=https
--slurm_request_timeout=30
```

The remote hostname, port, and API version are illustrative. Obtain the
actual connection parameters from the cluster administrator.

The REST API version must be supported by the remote Slurm installation.
Configuring a different version changes the endpoint URLs but does not
automatically adapt the request and response schemas used by the client.

Validate job submission, monitoring, cancellation, and accounting
recovery before using a different API version in production.

The REST application and standalone job monitor must use consistent
Slurm connection and authentication settings.

### Slurm authentication configuration

CAESAR-REST uses JWT credentials to authenticate requests to the
Slurm controller and accounting REST APIs.

The authentication subsystem is implemented in
`caesar_rest/slurm_auth.py` and is shared by the REST application
and the standalone job monitor.

Three authentication providers are supported:

- Local HS256 JWT signing (`LocalKeyTokenProvider`).
- Externally issued JWT file (`StaticTokenProvider`).
- SSH-based JWT acquisition (`SSHTokenProvider`).

#### Automatic authentication provider selection

The authentication provider is selected automatically according
to the configured credentials.

| Priority | Configuration | Authentication mechanism |
| --- | --- | --- |
| 1 | `--slurm_keyfile` is specified | Local HS256 JWT signing |
| 2 | No signing key; `--slurm_token_file` is specified | Externally issued JWT |
| 3 | Neither signing key nor token file is specified | SSH-based token acquisition |

No explicit authentication mode option is required.

A configured signing-key path always takes precedence over the
other credential options.

If a signing-key path or token-file path is explicitly configured
but cannot be read or used, initialization fails. CAESAR-REST
does not silently fall back to another authentication mechanism.

If neither a signing key nor a token file is specified, valid
SSH connection parameters and credentials must be provided.

This selection policy preserves backward compatibility with
existing deployments that use `--slurm_keyfile`, while allowing
integration with external Slurm clusters without access to their
JWT signing keys.

All providers use the same REST authentication headers:

```text
X-SLURM-USER-NAME
X-SLURM-USER-TOKEN
```

Job submission, monitoring, cancellation, accounting recovery,
and pipeline reconciliation use the same authentication interface.

#### Local JWT signing

Local JWT signing is intended for trusted deployments in which
CAESAR-REST is explicitly authorized to access the Slurm HS256
signing key.

For example:

```bash
--slurm_user=caesar
--slurm_keyfile=/SECURE/PATH/slurm_jwt_hs256.key
--slurm_token_lifespan=3600
--slurm_token_refresh_margin=120
```

CAESAR-REST generates and signs JWTs for the configured Slurm
execution identity and renews them automatically when required.

The signing key must be readable by the operating-system account
running CAESAR-REST and must be protected against unauthorized
access.

Possession of the cluster signing key is a privileged capability.
The generated JWT itself represents the configured Slurm
execution user and does not automatically grant administrative
job-management permissions.

Existing deployments using `--slurm_keyfile` do not require
additional authentication configuration.

For institutional or shared clusters, prefer authentication
mechanisms that do not distribute the cluster-wide signing key.

#### Externally issued JWT

CAESAR-REST can use a JWT generated by Slurm or supplied through
an authorized external token-management mechanism.

Configure the path to a local token file:

```bash
--slurm_user=caesar
--slurm_token_file=/SECURE/PATH/slurm.token
```

Do not configure `--slurm_keyfile` when using this mechanism.

The file may contain either a single compact JWT:

```text
eyJ...
```

or the output produced by `scontrol token`:

```text
SLURM_JWT=eyJ...
```

The JWT must represent the configured Slurm user and contain
valid identity and expiration claims.

Restrict access to the token file, for example:

```bash
chmod 600 /SECURE/PATH/slurm.token
```

This provider does not generate or renew tokens.

CAESAR-REST caches the supplied token while it remains locally
usable and reloads the file when another token is required.

An external process or administrator must replace the file
with a valid token before the next acquisition attempt.

Unlike local signing and SSH-based authentication, this
provider does not proactively renew credentials before
expiration.

The token file is not monitored continuously for changes.

This mechanism is useful for manual testing or integration
with an external credential-management service.

When replacing a token file programmatically, use an atomic
replacement operation and preserve its restrictive permissions.

#### SSH-based token acquisition

SSH-based authentication is intended for external Slurm
installations where CAESAR-REST is not authorized to access
the cluster-wide JWT signing key.

CAESAR-REST connects to an authorized cluster frontend using
the system OpenSSH client and requests a JWT by executing:

```bash
unset SLURM_JWT; scontrol token lifespan=3600
```

The command runs under the configured Slurm execution identity.

The token is generated and signed by the cluster's Slurm
authentication infrastructure. The signing key remains under
the control of the cluster administrator.

SSH is used only for obtaining authentication tokens. Scientific
jobs are submitted and managed exclusively through the Slurm
REST API.

A persistent SSH connection is not required.

##### Prerequisites

The following requirements must be satisfied:

- The OpenSSH client (`ssh`) must be installed on the
  CAESAR-REST host and available in the service process PATH.
- The CAESAR-REST host must be authorized to connect to the
  cluster frontend.
- Non-interactive public-key authentication must be available.
- The SSH login user must match the configured Slurm user.
- The remote execution user must be authorized to request
  its own JWT credentials.
- The `scontrol` command must be available in the remote
  non-interactive execution environment.
- The cluster must permit the requested JWT lifespan.
- The frontend SSH host key must be independently verified
  and recorded in the configured `known_hosts` file.

The CAESAR-REST operating-system service account must be able
to read its SSH credentials.

##### Prepare SSH credentials

Generate a dedicated SSH key as the operating-system account
running CAESAR-REST:

```bash
mkdir -p "$HOME/.ssh"
chmod 700 "$HOME/.ssh"

ssh-keygen -t ed25519 \
	-f "$HOME/.ssh/id_ed25519_slurm" \
	-C "caesar-rest-slurm-token"
```

The generated private key must remain on the CAESAR-REST host.

Provide only the corresponding public key
(`id_ed25519_slurm.pub`) to the cluster administrator.

For unattended operation, configure an SSH authentication
mechanism that does not require interactive passphrase entry,
such as a suitably managed SSH agent or a dedicated,
appropriately restricted service key.

Verify the SSH frontend host-key fingerprint using an
independent trusted source, such as the cluster administrator,
before registering it in the local `known_hosts` file.

Do not automatically trust an unverified SSH host key.

Recommended local permissions are:

```bash
chmod 700 "$HOME/.ssh"
chmod 600 "$HOME/.ssh/id_ed25519_slurm"
chmod 600 "$HOME/.ssh/known_hosts"
```

Keep private credentials on protected local storage rather
than in shared scientific data directories.

##### Restrict remote SSH access

Where supported by the cluster policies, ask the administrator
to restrict the dedicated SSH key to token acquisition.

For example, the administrator may install a trusted,
root-owned wrapper at:

```text
/usr/local/bin/caesar-slurm-token
```

An example wrapper is:

```bash
#!/bin/bash

set -euo pipefail

unset SLURM_JWT

exec /usr/bin/scontrol token lifespan=3600
```

Adapt the `scontrol` path and token lifespan to the cluster
installation.

The corresponding public-key entry in the remote user's
`authorized_keys` file could be restricted as follows:

```text
restrict,from="APP_SERVER_IP",command="/usr/local/bin/caesar-slurm-token" ssh-ed25519 PUBLIC_KEY caesar-rest-slurm-token
```

Replace `APP_SERVER_IP` with the actual source address seen
by the SSH frontend and `PUBLIC_KEY` with the public-key
material.

The forced command executes as the authorized service user,
not as root.

Such a restriction can prevent the dedicated key from opening
an interactive shell, forwarding connections, or executing
arbitrary remote commands.

This is an optional cluster-side security measure and should
be configured by the cluster administrator.

When a forced command sets a fixed token lifespan, the actual
issued lifespan may differ from the value requested by
CAESAR-REST. Configure compatible values on both sides.

##### Configure CAESAR-REST

An example external cluster configuration is:

```bash
--slurm_user=caesar
--slurm_host=slurm.cluster.example.org
--slurm_port=443
--slurm_api_version=v0.0.37
--slurm_rest_scheme=https
--slurm_request_timeout=30
--slurm_ssh_host=frontend.cluster.example.org
--slurm_ssh_port=22
--slurm_ssh_user=caesar
--slurm_ssh_key=/home/caesar/.ssh/id_ed25519_slurm
--slurm_ssh_known_hosts=/home/caesar/.ssh/known_hosts
--slurm_ssh_timeout=15
--slurm_token_lifespan=3600
--slurm_token_refresh_margin=120
```

These are illustrative options, not a complete application
startup command.

Use the actual REST hostname, SSH frontend, API version,
transport protocol, and authentication credentials provided
by the cluster administrator.

Do not specify `--slurm_keyfile` or `--slurm_token_file`.
Both options default to empty strings and may be omitted.

The SSH username may also be omitted when it is identical
to `--slurm_user`.

The REST hostname and SSH frontend hostname are independently
configurable.

##### SSH security and connection behavior

The SSH provider uses the system OpenSSH executable through
Python's `subprocess` interface. No additional Python SSH
library is required.

The provider enforces non-interactive authentication, explicit
identity selection, strict host-key verification, disabled
password authentication, disabled forwarding, and bounded
execution time.

The provider uses `-F /dev/null` and an explicitly configured
`known_hosts` file. User-defined SSH aliases, ProxyJump settings,
and general SSH configuration files are therefore not
automatically inherited.

The configured `known_hosts` file must contain the trusted
host key for the actual SSH frontend and port.

SSH command output and diagnostic output are not included
in authentication exception messages.

#### JWT lifecycle and automatic renewal

The authentication manager maintains a process-local JWT cache.

An initial token is obtained during Slurm client
initialization. If the selected authentication provider
cannot supply a token satisfying its local validation checks,
initialization fails.

Successful token acquisition does not by itself establish
that the Slurm REST service accepts the credential.
REST connectivity, authentication, and authorization must
also be verified against the target cluster.

Subsequent REST operations reuse the cached token while
it remains usable.

For local signing and SSH-based authentication, the
expiration time is obtained from the JWT `exp` claim.
A new token is acquired on demand when the remaining
lifetime falls below or equals the configured renewal
margin.

With the default configuration:

```bash
--slurm_token_lifespan=3600
--slurm_token_refresh_margin=120
```

a token is requested with a lifetime of one hour and
is eligible for renewal during the final two minutes
before expiration.

Renewal is triggered by the next authenticated operation;
there is no background token-renewal thread.

The actual expiration time returned by the issuer determines
the cache lifetime.

The renewal margin must be nonnegative and smaller than
the configured token lifespan. Tokens issued with a
remaining lifetime shorter than or equal to this margin
are rejected by providers supporting proactive renewal.

The externally issued token-file provider does not use
proactive renewal because it cannot generate replacement
credentials. It reloads its source file when the current
token is no longer usable.

Token acquisition and cache replacement are synchronized
within each process to avoid concurrent renewal attempts
from multiple threads.

Separate uWSGI worker processes and the standalone job
monitor maintain independent process-local caches.
Consequently, multiple processes may request tokens
independently.

Tokens generated through local signing or obtained through
SSH are not persisted to disk by the authentication manager.

#### Token verification and security considerations

Locally generated JWTs are signature-verified using the
configured HS256 signing key.

For externally issued JWTs, CAESAR-REST inspects the token
identity and expiration claims without verifying the
cryptographic signature locally.

Slurm remains responsible for authenticating these tokens
and enforcing the user's permissions.

The supported Slurm JWT format must contain a `sun` claim
matching the configured Slurm username and an integer
`exp` claim representing the expiration time.

Keep all signing keys, SSH private keys, token files, and
issued JWTs protected against unauthorized access.

Use HTTPS with certificate verification, or an equivalently
protected transport approved by the cluster administrator,
when transmitting bearer credentials to an external
Slurm REST endpoint.

Do not disable TLS certificate verification to work around
an untrusted certificate.

Slurm authentication is independent of the Keycloak/OIDC
authentication used to protect the public CAESAR-REST API.

The application authenticates its users through its
configured identity provider, while scientific jobs are
submitted using the configured Slurm execution identity.

#### Authentication troubleshooting

The Slurm client reports the selected authentication
provider during initialization:

```text
Slurm authentication mode: local_key
```

or:

```text
Slurm authentication mode: static_token
```

or:

```text
Slurm authentication mode: ssh
```

Check that the reported mechanism matches the intended
deployment configuration.

| Problem | Checks |
| --- | --- |
| Signing key cannot be loaded | Verify the configured path, file permissions, and installed JWT dependency |
| External token file cannot be used | Verify file permissions, token format, identity, and expiration |
| SSH token request fails | Verify hostname, port, public-key authorization, private-key access, and non-interactive SSH operation |
| SSH host-key verification fails | Verify the frontend fingerprint and configured `known_hosts` file |
| SSH token request times out | Verify connectivity, remote command availability, and SSH timeout |
| Token identity mismatch | Verify that SSH and Slurm usernames match the JWT identity |
| Token lifetime below renewal margin | Adjust the requested lifespan or renewal margin according to cluster policy |
| REST requests reject an acquired token | Verify Slurm JWT authentication, user authorization, and token expiration |
| Controller queries succeed but accounting queries fail | Verify SlurmDBD REST availability, JWT authentication, and accounting permissions |

CAESAR-REST does not automatically resubmit scientific jobs
after authentication or transport failures. Investigate an
ambiguous submission result before attempting another
submission, to avoid duplicate executions.

For further details, see the official
[Slurm JWT authentication documentation](https://slurm.schedmd.com/jwt.html).

### Slurm execution identity

The `--slurm_user` option identifies the cluster user under which
CAESAR-REST submits scientific jobs.

The user must be authorized to submit, inspect, and cancel its jobs,
and must have the required filesystem permissions on the shared
storage and compute nodes.

For SSH-based token acquisition, the SSH login identity must match
the configured Slurm user. When `--slurm_ssh_user` is omitted,
CAESAR-REST uses the value of `--slurm_user`.

The Slurm execution identity does not necessarily need to have the
same username as the CAESAR-REST operating-system service account.

However, both identities must have compatible filesystem permissions.
For conventional NFS deployments, numeric UID/GID consistency is
particularly important.

When connecting to an institutional cluster, coordinate the service
identity and its UID/GID with the cluster administrator. Avoid
numeric identity collisions with unrelated users on systems that
access the same shared storage.

Pipeline V2 creates private job workspaces with permissions `0700`.
Matching group membership alone is therefore insufficient when the
application-side and cluster-side users have different effective
filesystem UIDs.

Neither CAESAR-REST nor its scientific jobs require administrative
privileges on the cluster or shared filesystem.

See [Deployment prerequisites](prerequisites.md) for shared storage
and identity-mapping requirements.

### Slurm partition and accounting account

The target partition and Slurm accounting account can be configured
using:

```bash
--slurm_queue=PARTITION_NAME
--slurm_account=ACCOUNT_NAME
```

Both options are optional.

When a nonempty partition is configured, CAESAR-REST includes the
`partition` field in the Slurm job submission payload.

When a nonempty accounting account is configured, CAESAR-REST includes
the `account` field in the submission payload.

When either option is omitted or empty, its corresponding field is
omitted and Slurm applies the appropriate default scheduling
configuration.

These options apply to standalone scientific applications, staged
preparation jobs, and Pipeline V2 jobs.

The configured Slurm user must be authorized to use the selected
partition and accounting account.

A Slurm accounting account is distinct from a Linux user or group.
Linux UID/GID values and supplementary group membership are managed
by the operating system and cluster identity infrastructure.

The partition and accounting account are deployment-level settings,
not scientific application options exposed to REST clients.

> **Migration note:** Earlier CAESAR-REST versions did not include the
> configured partition in the Slurm submission payload. Existing
> deployments should verify that their configured `--slurm_queue`
> identifies a valid partition. To preserve the previous behavior of
> allowing Slurm to select the default partition, set
> `--slurm_queue=`.

### Slurm batch execution environment

Scientific jobs submitted through Slurm execute in the environment
provided by the target computing cluster.

The software available on the CAESAR-REST application host does
not necessarily correspond to the software available on the
Slurm compute nodes.

Institutional computing clusters commonly provide multiple versions
of Python, compilers, MPI implementations, container runtimes,
and scientific libraries through environment module systems such
as Environment Modules or Lmod.

CAESAR-REST supports administrator-controlled configuration of the
batch execution environment, allowing the required software
environment to be initialized before scientific processing begins.

This configuration applies to:

- Standalone scientific application jobs.
- Legacy staged pipeline jobs.
- Preparation-only jobs.
- Scientific Pipeline V2 jobs using the standalone worker.

The execution environment is independent of the selected Slurm
authentication provider.

Local JWT signing, externally issued JWT credentials, and SSH-based
JWT acquisition can all be used with the same batch execution
environment configuration.

#### Execution environment options

The following deployment options are available:

| Option | Description | Default |
| --- | --- | --- |
| `--slurm_module_init` | Absolute path to the module initialization script on the cluster | Empty |
| `--slurm_module_paths` | Colon-separated additional module search directories | Empty |
| `--slurm_modules` | Comma-separated modules to load in the configured order | Empty |
| `--slurm_container_executable` | Container runtime executable name or absolute path on the cluster | `singularity` |

The Python interpreter used by staged scientific execution and the
standalone Pipeline V2 worker is configured through the existing option:

| Option | Description | Default |
| --- | --- | --- |
| `--pipeline_python_executable` | Absolute path to the cluster-side Python interpreter | `/usr/bin/python3` |

These options are deployment-level settings.

They are not exposed as scientific application options, and REST
clients cannot override the configured module initialization script,
module names, or container executable through scientific job
registration or submission requests.

#### Batch environment initialization

CAESAR-REST constructs an explicit initial environment for the
Slurm REST job submission.

The historical initial executable search path is retained:

```text
/bin:/usr/bin/:/usr/local/bin/
```

The submitted job environment also contains the trusted container
runtime executable configuration.

CAESAR-REST does not copy the complete application-host process
environment into submitted Slurm jobs.

In particular, Slurm authentication credentials and SSH credentials
are not propagated through the batch environment configuration.

When a module initialization script is configured, the generated
batch script performs the following operations on the compute node:

1. Initialize the environment module system.
2. Verify that the `module` command is available.
3. Add any configured additional module search directories.
4. Load the configured modules in the specified order.
5. Establish the configured scientific container executable.
6. Continue with scientific execution or staged worker preparation.

Failure of module initialization, additional module search-path
configuration, or module loading terminates the batch job before
scientific processing begins.

The generated module initialization commands are shell-quoted
and use validated deployment configuration values.

The module initialization script itself must be trusted and
protected against unauthorized modification, since it is sourced
as shell code on the compute node.

#### Configure the environment module system

Specify the absolute cluster-side path to the initialization
script through:

```bash
--slurm_module_init=/etc/profile.d/modules.sh
```

The correct initialization script depends on the target cluster
and must be confirmed with its administrator.

A module initialization script is required when either additional
module search directories or modules to load are configured.

For example, the following configuration loads a Python module
followed by a Singularity module:

```bash
--slurm_module_init=/etc/profile.d/modules.sh
--slurm_modules=Python-3.12.9,singularity-4.3.1
```

Modules are loaded in the specified order.

Use module names exactly as provided by the target cluster.

Versioned module names such as `Python/3.12.9` or
`singularity/4.3.1` are also supported when those are the names
defined by the cluster module system.

Do not include shell commands, command arguments, or arbitrary
shell expressions in the module list.

##### Additional module search directories

Many cluster module initialization scripts automatically
configure the default `MODULEPATH`.

If the required software modules are already discoverable after
initialization, leave `--slurm_module_paths` empty.

When additional module directories are required, specify them
as a colon-separated list of absolute cluster-side paths:

```bash
--slurm_module_paths=/opt/site/modules:/opt/science/modules
```

CAESAR-REST adds these directories using the module system's
`module use` command.

The configured directory order determines their relative search
priority. In this example, `/opt/site/modules` has higher
priority than `/opt/science/modules`.

Additional search directories are configured before loading
the requested modules.

##### Module configuration validation

The module initialization path and additional module search
directories must be normalized absolute paths.

Empty entries in module lists or module search-path lists are
not permitted.

For example, the following configurations are invalid:

```text
Python-3.12.9,,singularity-4.3.1
/opt/site/modules::/opt/science/modules
```

Configuration validation is performed by the CAESAR-REST
application before scheduler submission.

The validation does not require the remote module initialization
script or module directories to exist on the application host.

Their actual availability is determined when the generated
batch script executes on the target cluster.

#### Configure the scientific container runtime

CAESAR-REST uses the Singularity-compatible container command
interface for scientific execution.

The default executable is:

```bash
--slurm_container_executable=singularity
```

This preserves the historical behavior for installations where
Singularity is already available in the batch execution environment.

A different executable name can be configured, for example:

```bash
--slurm_container_executable=apptainer
```

Alternatively, specify an absolute path to the installed runtime:

```bash
--slurm_container_executable=/opt/tools/singularity-4.3.1/bin/singularity
```

The executable setting accepts a single executable name or a
normalized absolute executable path.

It does not accept a shell command containing additional
arguments.

For example, the following is not a valid executable setting:

```text
singularity run
```

The existing scientific container command construction supplies
the runtime subcommands, bind mounts, environment variables,
container image path, and other required execution arguments.

Selecting a different executable does not change the scientific
application contract.

Alternative Singularity-compatible runtimes must be validated
against the container execution options used by CAESAR-REST,
including private workspace bindings and the isolation options
used by Pipeline V2.

The executable path is interpreted on the compute node, not on
the CAESAR-REST application host.

##### Container runtime propagation to Pipeline V2

Pipeline V2 executes a standalone Python worker on the Slurm
compute node.

The worker receives the configured container executable through
the trusted batch environment variable:

```text
CAESAR_CONTAINER_EXECUTABLE
```

CAESAR-REST sets this variable when constructing the Slurm job
environment.

The standalone worker resolves and validates the executable
before scientific container execution.

The worker retains its standard-library-only implementation.
Installing the complete CAESAR-REST Python environment on every
compute node is not required.

Container executable selection does not modify the scientific
execution specification or its schema version.

The internal environment variable is not a public REST API
parameter. Administrators should configure the runtime through
`--slurm_container_executable` rather than modifying scientific
job payloads or worker specifications.

#### Configure the cluster-side Python interpreter

For staged execution and Pipeline V2, configure an appropriate
Python interpreter on the compute nodes:

```bash
--pipeline_python_executable=/usr/bin/python3
```

The configured interpreter must support the Python language
features and standard-library functionality used by the
standalone worker.

Some institutional clusters provide older system Python versions
while offering more recent Python installations through
environment modules.

In this case, configure both the required environment module
and the absolute interpreter path.

For example:

```bash
--slurm_module_init=/etc/profile.d/modules.sh
--slurm_modules=Python-3.12.9
--pipeline_python_executable=/opt/compilers/Python/Python-3.12.9/bin/python3
```

Specifying an absolute interpreter path identifies the executable
but does not necessarily initialize its required library
environment.

The corresponding module may also configure `LD_LIBRARY_PATH`,
`PATH`, or other variables required by the Python installation.

The Python module and container runtime module are loaded in
the same batch shell before the standalone worker is invoked.

The worker and its child container runtime process therefore
inherit the initialized software environment.

Changing `--pipeline_python_executable` does not change the
Python interpreter used to run the CAESAR-REST web application
or the standalone job monitor.

#### Example: existing standalone Slurm deployment

For an existing installation where Python and Singularity are
already available in the normal batch environment, no additional
module configuration is required.

The following explicit configuration preserves the defaults:

```bash
--slurm_module_init=
--slurm_module_paths=
--slurm_modules=
--slurm_container_executable=singularity
--pipeline_python_executable=/usr/bin/python3
```

No environment module initialization commands are added to the
generated batch script when module initialization is disabled.

#### Example: institutional cluster with environment modules

Consider a computing cluster using Environment Modules with
the following software installation:

- Module initialization: `/etc/profile.d/modules.sh`.
- Python module: `Python-3.12.9`.
- Singularity module: `singularity-4.3.1`.
- Python interpreter:
  `/opt/compilers/Python/Python-3.12.9/bin/python3`.
- Container runtime:
  `/opt/tools/singularity-4.3.1/bin/singularity`.

The corresponding CAESAR-REST deployment options are:

```bash
--slurm_module_init=/etc/profile.d/modules.sh
--slurm_module_paths=
--slurm_modules=Python-3.12.9,singularity-4.3.1
--slurm_container_executable=/opt/tools/singularity-4.3.1/bin/singularity
--pipeline_python_executable=/opt/compilers/Python/Python-3.12.9/bin/python3
```

This example assumes that the module initialization script
already configures the directories containing the required
module definitions.

The software versions and executable paths are illustrative.
Adapt them to the software provided by the target cluster.

A simplified generated batch script begins with:

```bash
#!/bin/bash

set -e

source /etc/profile.d/modules.sh || exit 1

type module >/dev/null 2>&1 || {
	echo "Slurm module initialization failed" >&2
	exit 1
}

module load Python-3.12.9 || exit 1
module load singularity-4.3.1 || exit 1

set -e

export CAESAR_CONTAINER_EXECUTABLE=/opt/tools/singularity-4.3.1/bin/singularity
```

For a standalone scientific application, the generated container
execution command follows this initialization sequence.

For Pipeline V2, the following operations occur after environment
initialization:

1. Verify the standalone worker archive checksum.
2. Execute the preparation phase using the configured Python
   interpreter.
3. Execute the scientific container through the same standalone
   worker.

The module environment is established before either worker phase
begins.

#### Verify the cluster execution environment

Before enabling scientific execution against an external cluster,
verify that the selected software environment can be initialized
in a non-interactive shell.

Testing only an interactive SSH login is insufficient because
login shells may initialize additional environment settings
that are not present in Slurm batch jobs.

The following example tests the module system using a minimal
shell environment:

```bash
env -i \
	HOME="$HOME" \
	USER="$USER" \
	LOGNAME="$USER" \
	SHELL=/bin/bash \
	PATH="/bin:/usr/bin:/usr/local/bin" \
	/bin/bash --noprofile --norc <<'EOF'

set -e

# - Initialize the cluster module environment
source /etc/profile.d/modules.sh

# - Load required software modules
module load Python-3.12.9
module load singularity-4.3.1

# - Inspect the resulting software environment
type module
echo "MODULEPATH=$MODULEPATH"
echo "PATH=$PATH"
echo "LD_LIBRARY_PATH=${LD_LIBRARY_PATH:-}"

# - Verify the Python interpreter
command -v python3
python3 --version

/opt/compilers/Python/Python-3.12.9/bin/python3 \
	-c 'import hashlib, json, pathlib, subprocess, shutil, zipfile, ssl; print("PYTHON_RUNTIME_OK")'

# - Verify the container runtime
command -v singularity

/opt/tools/singularity-4.3.1/bin/singularity --version

echo "BATCH_ENVIRONMENT_OK"

EOF
```

Replace the initialization script, module names, and executable
paths with the actual cluster configuration.

The test should be performed using the configured Slurm
execution identity.

If this test succeeds on the cluster frontend, repeat the
verification inside an actual Slurm batch allocation.

A successful frontend test does not establish that the same
software installations, module definitions, and shared
filesystems are available on every compute node.

An executable version check also does not establish that
scientific container execution is supported. A subsequent
container execution test is required.

#### Execution environment troubleshooting

The following checks may help diagnose batch environment
configuration problems:

| Problem | Checks |
| --- | --- |
| Invalid execution environment configuration at application startup | Verify option syntax, normalized absolute paths, module names, and required module initialization settings |
| Module initialization script cannot be sourced | Verify the script path, permissions, and availability on the compute node |
| `module` command unavailable | Verify that the selected initialization script defines the module command in a non-interactive Bash shell |
| Requested module cannot be found | Verify `MODULEPATH`, module names, versions, and additional module search directories |
| Module conflict | Verify module dependencies, compatibility, and loading order |
| Python fails to start | Verify the configured interpreter path and required shared libraries |
| Python worker fails to import standard-library modules | Verify the Python installation and compatibility with the standalone worker |
| Container executable not found | Verify the configured executable path or the initialized batch `PATH` |
| Container runtime cannot load shared libraries | Verify the corresponding software module and `LD_LIBRARY_PATH` |
| Container starts but cannot access scientific inputs | Verify cluster storage paths, container bind mounts, and execution identity permissions |

When module initialization or loading fails, inspect the
Slurm batch job output before retrying scientific execution.

Successful Slurm JWT authentication does not imply that the
scientific software environment has been configured correctly.

#### Relationship to job monitoring

The standalone job monitoring service does not construct
scientific batch execution scripts.

It therefore does not require the module initialization,
additional module search-path, module loading, or container
executable options.

The monitoring service must continue to use connection and
authentication settings consistent with those of the submitting
CAESAR-REST application.

See [Job monitoring](job-monitoring.md) for the corresponding
service configuration.

### Shared storage configuration

Application-side and cluster-side paths may differ.

Configure both sides so submitted jobs can locate the expected inputs,
models, and output directories.

For example, the CAESAR-REST host may use:

```bash
--datadir=/storage/caesar-rest/data
--jobdir=/storage/caesar-rest/jobs
--modeldir=/storage/caesar-rest/models
```

while the cluster accesses the same underlying filesystem through:

```bash
--slurm_datadir=/cluster-storage/caesar-rest/data
--slurm_jobdir=/cluster-storage/caesar-rest/jobs
--slurm_modeldir=/cluster-storage/caesar-rest/models
```

Pipeline V2 additionally requires persistent artifact retention and
consistent application-side and cluster-side artifact paths:

```bash
--pipeline_artifact_retention_root=/storage/caesar-rest/pipeline-artifacts
--pipeline_artifact_retention_root_cluster=/cluster-storage/caesar-rest/pipeline-artifacts
```

The Slurm batch working directory must exist on the compute nodes and
be writable by the configured Slurm execution identity.

Scientific container images must be available at the configured image
paths on the compute nodes.

The container image path identifies the scientific software image,
whereas `--slurm_container_executable` identifies the host-side
container runtime used to execute that image.

These are independent configuration settings.

Container image paths are not automatically translated by the
Slurm job, data, and model directory mapping options.

When using environment modules to provide the container runtime,
configure the required modules as described in
[Slurm batch execution environment](#slurm-batch-execution-environment).

See [Deployment prerequisites](prerequisites.md) and
[Pipeline artifact retention](artifact-retention.md) for further details.

## Job monitoring and accounting recovery

Run `run_jobmonitor.py` as a **separate CAESAR-REST service**,
configured with MongoDB, the selected scheduler, and the same Slurm
REST connection and authentication settings as the REST application.

The default scheduler is `slurm`.

The monitor supports the same automatic authentication provider
selection as the REST application:

- Local JWT signing.
- Externally issued JWT files.
- SSH-based JWT acquisition.

The monitor maintains its own process-local JWT cache and acquires
or renews credentials independently of the REST application.

For example, a trusted deployment using local JWT signing can
start the monitor with:

```bash
run_jobmonitor.py \
	--job_scheduler=slurm \
	--dbhost=127.0.0.1 \
	--dbport=27017 \
	--dbname=caesardb \
	--slurm_host=SLURM_HOST \
	--slurm_port=6820 \
	--slurm_api_version=v0.0.36 \
	--slurm_rest_scheme=http \
	--slurm_request_timeout=10 \
	--slurm_user=caesar \
	--slurm_keyfile=/SECURE/PATH/slurm_jwt_hs256.key
```

For an external cluster using SSH-based authentication:

```bash
run_jobmonitor.py \
	--job_scheduler=slurm \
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
	--slurm_ssh_key=/home/caesar/.ssh/id_ed25519_slurm \
	--slurm_ssh_known_hosts=/home/caesar/.ssh/known_hosts \
	--slurm_ssh_timeout=15 \
	--slurm_token_lifespan=3600 \
	--slurm_token_refresh_margin=120
```

The connection parameters and credential paths are illustrative.
Use the actual values configured for the deployment.

When using SSH authentication, do not specify a JWT signing-key
path or an external token file.

The operating-system account running the monitor must be able
to access the configured credentials.

See [Slurm authentication configuration](#slurm-authentication-configuration)
for authentication provider requirements, token renewal, and
security considerations.

The job monitor does not require the Slurm partition or accounting
account options because it does not submit scientific jobs.

The monitor first queries the Slurm controller.

For a previously `RUNNING` job missing from the controller result,
it calls `SlurmJobManager.get_accounting_job_status()` on:

```text
GET /slurmdb/<API_VERSION>/job/{job_id}
```

For the default API version, this corresponds to:

```text
GET /slurmdb/v0.0.36/job/{job_id}
```

The accounting response is used only if the returned job record matches
the expected ID and can be normalized to a recognized terminal result
(`SUCCESS`, `FAILURE`, `CANCELED`, or `TIMED-OUT`).

Otherwise, the monitor falls back to the historical `CLEARED` state:
it does not assume success from a missing controller record.

This behavior is implemented in `caesar_rest/job_monitor.py` and
`caesar_rest/slurm_client.py`.

**Troubleshooting:** If jobs complete on Slurm but appear as `CLEARED`
in CAESAR-REST, verify:

- SlurmDBD availability and accounting configuration.
- Availability of the accounting REST endpoint for the configured
  API version.
- Consistency of the REST application and job monitor connection
  settings.
- The expected Slurm job IDs.
- JWT authentication and user authorization.
- Compatibility of the accounting response schema with the
  CAESAR-REST client.

Investigate these conditions before changing the monitor's
state-handling logic.

For multi-stage Pipeline V2 jobs, job monitoring and artifact retention
are distinct services; downstream stages consume registered and
retained artifacts.

See [Job monitoring](job-monitoring.md) and
[Pipeline artifact retention](artifact-retention.md).

CAESAR-REST's separate `run_accounter.py` service is documented under
[Accounting](accounting.md) and is not needed to expose SlurmDBD
REST accounting.

## Operational checklist

Before enabling the Slurm backend in production:

1. Verify that Munge (where used), `slurmctld`, the relevant `slurmd`
   instances, and `slurmdbd` are healthy.
2. Verify that the deployed Slurm REST daemon exposes both controller
   and accounting endpoints for the selected REST API version.
3. Test network connectivity from the CAESAR-REST host to the Slurm
   REST endpoint.
4. For HTTPS deployments, verify that TLS certificate validation
   succeeds.
5. Confirm that the intended authentication provider is selected:
   local signing, external token file, or SSH-based acquisition.
6. Verify that the configured credentials are readable by the
   CAESAR-REST service account and protected against unauthorized
   access.
7. For SSH-based authentication, verify non-interactive SSH access,
   frontend host-key verification, and successful JWT acquisition.
8. Test controller and accounting endpoints with authorized JWT
   credentials. Inspect the JSON `errors` field even when HTTP
   requests return status 200.
9. Verify token reacquisition or renewal according to the selected
   authentication mechanism.
10. Confirm that the configured Slurm execution user is authorized to
    use the selected partition and accounting account, if specified.
11. Confirm that CAESAR-REST and its standalone job monitor use
    consistent Slurm connection and authentication settings.
12. Verify that both services initialize successfully and that
    authentication credentials are not exposed in their logs.
13. Verify that shared job, data, model, and artifact-retention
    directories are accessible from the appropriate hosts.
14. Verify that the Slurm execution identity can access private
    job workspaces and write scientific job outputs.
15. Verify that the required scientific container images and the
    configured Singularity-compatible runtime executable are
    available on the compute nodes.
16. For deployments using environment modules, verify that the
    configured initialization script and additional module search
    directories are available on the compute nodes.
17. Verify that the required modules can be loaded in the configured
    order from a non-interactive batch environment.
18. For staged execution and Pipeline V2, verify that the configured
    Python interpreter can execute the standalone worker and import
    its required standard-library modules.
19. Submit a minimal test job and verify that the expected execution
    identity, partition, accounting account, batch environment, and
    shared filesystem paths are used.
20. Verify that the configured container runtime can execute a
    representative scientific container on the compute nodes.
21. Verify job monitoring, cancellation, and terminal-state recovery
    through accounting.
22. For Pipeline V2, verify staged input preparation, scientific
    execution, artifact registration, retention, and downstream
    artifact consumption.

For remote computing clusters, coordinate infrastructure-level checks
with the cluster administrator.

Successful authentication and REST connectivity tests do not by
themselves establish full compatibility with a remote execution
environment.

## References

- [Slurm REST API details](https://slurm.schedmd.com/rest.html)
- [Slurm REST API quick start](https://slurm.schedmd.com/rest_quickstart.html)
- [Slurm `slurmrestd` manual](https://slurm.schedmd.com/slurmrestd.html)
- [Slurm JWT authentication](https://slurm.schedmd.com/jwt.html)
- [Original CAESAR-REST README archive](../archive/ORIGINAL_README.md)


