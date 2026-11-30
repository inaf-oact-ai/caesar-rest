# Slurm deployment

Slurm is the **recommended execution backend** for CAESAR-REST. This guide covers the Slurm cluster services, JWT-enabled `slurmrestd`, and the configuration needed for CAESAR-REST job submission, monitoring, and Pipeline V2 execution.

CAESAR-REST uses the Slurm REST API for job submission, monitoring,
cancellation, and accounting recovery. The REST API version and transport
protocol are configurable, with `v0.0.36` and HTTP as the historical
deployment defaults.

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
- A Slurm user authorized to submit and inspect jobs, a JWT signing arrangement, and network access between CAESAR-REST and `slurmrestd`.
- Shared or mapped job, data, model, and (for staged pipelines) retained-artifact paths visible where execution occurs. Scientific container images must be available to the compute nodes.

The Python application is installed separately using the [`slurm` optional dependency group](../installation.md), usually together with `auth` and `server`. MongoDB stores CAESAR-REST job and pipeline metadata; **it is not a substitute for SlurmDBD**.

In this section we provide some guidance on how to set up a Slurm cluster, including creation of the `munge` and `slurm` users, installing Munge, creating a shared Munge key, provisioning MariaDB, creating Slurm's accounting database, and configuring the controller and compute nodes. Those steps are cluster-administration tasks and depend on OS and Slurm release, so double-check them against the official Slurm documentation.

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
- Permitted Slurm partition and accounting account.
- Shared filesystem mount paths and access permissions.
- Cluster-visible batch working directory.
- Available scientific container runtime and image locations.
- Applicable resource limits and cluster usage policies.

The remaining installation instructions in this guide are intended
primarily for administrators provisioning a new Slurm installation.

When connecting to an existing cluster, proceed directly to
[REST endpoint verification](#verify-rest-endpoints) and
[CAESAR-REST configuration](#configure-caesar-rest-for-slurm).

The current CAESAR-REST JWT implementation requires access to
authorized HS256 signing key material. For shared institutional
clusters, this requirement must be reviewed with the cluster
administrator because distributing a cluster-wide signing key may
violate the site's security policies.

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

Create a JWT HMAC key at `/var/spool/slurmctld/jwt_hs256.key`:   

```bash
sudo dd if=/dev/random of=/var/spool/slurmctld/jwt_hs256.key bs=32 count=1
sudo chown slurm:slurm /var/spool/slurmctld/jwt_hs256.key
sudo chmod 0600 /var/spool/slurmctld/jwt_hs256.key
```

This will be used by both `slurmctld` and `slurmdbd` services. The `AuthAltParameters` configuration parameter (see below) is used to identify the key path. 

> **Security warning**: The JWT HMAC signing key is highly sensitive. Anyone possessing it may be able to generate valid Slurm authentication tokens for different user identities. CAESAR-REST currently generates JWTs using key material supplied through --slurm_keyfile. Access to this key must therefore be restricted to explicitly trusted processes and administrators. Never commit the signing key to a repository or expose it in logs. For production deployments, consider a dedicated token-issuing service to avoid distributing the signing key.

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
export SLURM_HOST="SLURM_HOSTNAME"
export SLURM_PORT="6820"
export SLURM_REST_SCHEME="http"
export SLURM_API_VERSION="v0.0.36"
export SLURM_USER="caesar"

# Populate SLURM_JWT securely with a valid, short-lived token.

SLURM_REST_BASE_URL="${SLURM_REST_SCHEME}://${SLURM_HOST}:${SLURM_PORT}"
```

Verify the controller endpoint:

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

For an HTTPS endpoint, set `SLURM_REST_SCHEME="https"` and configure
the appropriate port, typically `443` when using a reverse proxy.

Ensure that TLS certificate verification succeeds. Do not disable
certificate verification as a workaround for an untrusted certificate.

Successful endpoint queries confirm REST connectivity and authentication
but do not, by themselves, establish full compatibility with all
CAESAR-REST submission and monitoring operations.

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
| `--slurm_keyfile` | Key material used by the current client to generate JWTs | Empty |
| `--slurm_queue` | Target Slurm partition | Empty |
| `--slurm_account` | Slurm accounting account | Empty |
| `--slurm_batch_workdir` | Cluster-side batch working directory | `/opt/slurm/batchlogs/caesar-rest` |
| `--slurm_jobdir` | Job directory as visible to the cluster | `/mnt/storage/jobs` |
| `--slurm_datadir` | Data directory as visible to the cluster | `/mnt/storage/data` |
| `--slurm_modeldir` | Model directory as visible to the cluster | `/mnt/storage/models` |
| `--slurm_max_cores_per_job` | Configured maximum CPU cores per job | `4` |

See [CLI options](../reference/cli-options.md) and the implementation in
`caesar_rest/slurm_client.py` for the complete interface.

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

### Slurm execution identity

The `--slurm_user` option identifies the cluster user under which
CAESAR-REST submits scientific jobs.

The user must be authorized to submit, inspect, and cancel its jobs,
and must have the required filesystem permissions on the shared
storage and compute nodes.

The Slurm execution identity does not necessarily need to have the
same username as the CAESAR-REST operating-system service account.

However, both identities must have compatible filesystem permissions.
For conventional NFS deployments, numeric UID/GID consistency is
particularly important.

Pipeline V2 creates private job workspaces with permissions `0700`.
Matching group membership alone is therefore insufficient when the
application-side and cluster-side users have different effective
filesystem UIDs.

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

See [Deployment prerequisites](prerequisites.md) and
[Pipeline artifact retention](artifact-retention.md) for further details.

## Job monitoring and accounting recovery

Run `run_jobmonitor.py` as a **separate CAESAR-REST service**,
configured with MongoDB, the selected scheduler, and the same Slurm
REST connection and authentication settings as the REST application.

The default scheduler is `slurm`.

For example:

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
  --slurm_user=SLURM_USER \
  --slurm_keyfile=/path/to/authorized/jwt.key
```

For a remote computing cluster, replace the connection and authentication
parameters with the values provided by the cluster administrator.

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
5. Test controller and accounting endpoints with authorized JWT
   credentials.
6. Confirm that the configured Slurm execution user is authorized to
   use the selected partition and accounting account, if specified.
7. Confirm that CAESAR-REST and its standalone job monitor use
   consistent Slurm connection and authentication settings.
8. Verify that shared job, data, model, and artifact-retention
   directories are accessible from the appropriate hosts.
9. Verify that the Slurm execution identity can access private
   job workspaces and write scientific job outputs.
10. Verify that the required scientific container images and the
    Singularity/Apptainer runtime are available on the compute nodes.
11. Submit a test job and verify that the expected partition and
    accounting account are selected.
12. Verify job monitoring, cancellation, and terminal-state recovery
    through accounting.
13. For Pipeline V2, verify staged input preparation, scientific
    execution, artifact registration, retention, and downstream
    artifact consumption.

For remote computing clusters, coordinate infrastructure-level checks
with the cluster administrator.

## References

- [Slurm REST API details](https://slurm.schedmd.com/rest.html)
- [Slurm REST API quick start](https://slurm.schedmd.com/rest_quickstart.html)
- [Slurm `slurmrestd` manual](https://slurm.schedmd.com/slurmrestd.html)
- [Slurm JWT authentication](https://slurm.schedmd.com/jwt.html)
- [Original CAESAR-REST README archive](../archive/ORIGINAL_README.md)


