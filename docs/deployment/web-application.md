# Web application in production

CAESAR-REST can be deployed behind Nginx using uWSGI and a Unix-domain
socket. Nginx provides the public HTTPS endpoint, while uWSGI serves
the Flask application locally.

This guide also explains how to configure Slurm execution
authentication, enable Keycloak/OpenID Connect (OIDC) authentication,
and configure the Python TLS trust required for communication with
external HTTPS services.

The paths, hostnames, service names and ports below are **deployment examples**. Substitute your actual values and verify the WSGI entry point and application startup options against the installed CAESAR-REST version. The repository's older `config/uwsgi/` examples are retained as historical references; in particular, do not copy their Python 2.7 paths into a current deployment. For Keycloak installation, TLS certificate issuance, realm and OIDC client setup, see [Keycloak and OpenID Connect authentication](authentication.md).

## 1. Install the application and prepare its runtime

Install CAESAR-REST in a dedicated Python environment according to the [installation guide](../installation.md). For a uWSGI deployment that uses Slurm and Keycloak authentication, install the corresponding optional dependencies from the repository root:

```bash
python -m pip install -e '.[slurm,auth,server]'
python -m pip check
```

The `auth` extra installs the INAF `flask-oidc-ex` fork at the revision pinned in `pyproject.toml`; the `server` extra installs uWSGI. Add or replace optional extras to match your chosen job backend. Use a consistent interpreter and environment for installation and service startup.

Prepare a runtime directory for the uWSGI socket and ensure that the application service account can create the socket there. The Nginx worker must be able to access the socket. For example, if CAESAR-REST runs as `caesar` and Nginx runs as group `www-data`, the runtime directory, socket ownership and modes must be configured accordingly. Avoid exposing the application's internal uWSGI socket as a public HTTP listener.

## 2. Run CAESAR-REST with uWSGI

The recommended deployment uses a Bash launcher (`launch_app.sh`) to configure CAESAR-REST and start uWSGI. The following example illustrates the essential settings; adapt the paths and application options to your installation.

```bash
#!/bin/bash
set -e

# - Python environment
VENV="/opt/caesar-rest/venv"
UWSGI_EXE="$VENV/bin/uwsgi"
FILE="$VENV/bin/run_app.py"

# - uWSGI settings
UWSGI_SOCKET="/opt/caesar-rest/run/caesar-rest.sock"
NWORKERS=1
NTHREADS=1
SOCKET_TIMEOUT=65

# - CAESAR-REST application settings
PYARGS="--db --dbhost=127.0.0.1 --dbname=caesardb --dbport=27017"
PYARGS="$PYARGS --datadir=/opt/caesar-rest/data"
PYARGS="$PYARGS --jobdir=/opt/caesar-rest/jobs"
PYARGS="$PYARGS --modeldir=/opt/caesar-rest/models"

# - Prepare the socket directory
mkdir -p "$(dirname "$UWSGI_SOCKET")"

# - Start uWSGI
exec "$UWSGI_EXE" \
	--wsgi-file="$FILE" \
	--callable=app \
	--pyargv="$PYARGS" \
	--workers="$NWORKERS" \
	--enable-threads \
	--threads="$NTHREADS" \
	--socket="$UWSGI_SOCKET" \
	--socket-timeout="$SOCKET_TIMEOUT" \
	--master \
	--chmod-socket=666 \
	--buffer-size=32768 \
	--vacuum \
	--die-on-term
```

The `FILE` variable identifies the installed CAESAR-REST WSGI entry point (`run_app.py`). Its location depends on the Python environment and installation method.

The `PYARGS` variable contains command-line options intended for CAESAR-REST, rather than uWSGI. The launcher passes these options to the Python application through `--pyargv="$PYARGS"`. This example assumes whitespace-separated options without embedded spaces; more complex argument values require additional handling.

The launcher uses `exec` to replace the Bash process with uWSGI, allowing systemd to supervise the server directly.

The Unix socket must match the Nginx `uwsgi_pass` directive in Section 4. Its parent directory must exist, and its ownership and permissions must allow the Nginx worker to connect. The example uses socket mode `666`, matching the tested deployment; for shared production hosts, prefer `660` with appropriate group permissions and restricted directory access.

### Configure Slurm execution and authentication

When using Slurm as the execution backend, configure the scheduler
connection, authentication credentials, cluster-visible storage
paths, and scientific batch execution environment in `launch_app.sh`.

The batch execution environment determines which software modules,
Python interpreter, and container runtime are used on the Slurm
compute nodes.

These settings are independent of the Python environment used
to run the CAESAR-REST web application itself.

Add the following options after the existing `PYARGS` assignments
and before the command that starts uWSGI.

#### Slurm connection and execution settings

For example:

```bash
# - Slurm execution backend
SLURM_HOST="slurm.cluster.example.org"
SLURM_PORT=443
SLURM_API_VERSION="v0.0.37"
SLURM_REST_SCHEME="https"
SLURM_REQUEST_TIMEOUT=30
SLURM_USER="caesar"

# - Slurm scheduling options
SLURM_QUEUE=""
SLURM_ACCOUNT=""

# - Cluster-visible storage paths
SLURM_BATCH_WORKDIR="/storage/caesar-rest/slurm/logs"
SLURM_JOB_DIR="/storage/caesar-rest/jobs"
SLURM_DATA_DIR="/storage/caesar-rest/data"
SLURM_MODEL_DIR="/storage/caesar-rest/models"

# - Slurm application arguments
PYARGS="$PYARGS --job_scheduler=slurm"
PYARGS="$PYARGS --slurm_host=$SLURM_HOST"
PYARGS="$PYARGS --slurm_port=$SLURM_PORT"
PYARGS="$PYARGS --slurm_api_version=$SLURM_API_VERSION"
PYARGS="$PYARGS --slurm_rest_scheme=$SLURM_REST_SCHEME"
PYARGS="$PYARGS --slurm_request_timeout=$SLURM_REQUEST_TIMEOUT"
PYARGS="$PYARGS --slurm_user=$SLURM_USER"
PYARGS="$PYARGS --slurm_queue=$SLURM_QUEUE"
PYARGS="$PYARGS --slurm_account=$SLURM_ACCOUNT"
PYARGS="$PYARGS --slurm_batch_workdir=$SLURM_BATCH_WORKDIR"
PYARGS="$PYARGS --slurm_jobdir=$SLURM_JOB_DIR"
PYARGS="$PYARGS --slurm_datadir=$SLURM_DATA_DIR"
PYARGS="$PYARGS --slurm_modeldir=$SLURM_MODEL_DIR"
```

The hostname, API version, connection protocol, storage paths,
partition, and accounting account must match the target Slurm
installation.

The cluster-visible storage paths must refer to the same underlying
scientific data and job directories configured for the REST
application.

For example, if the application and cluster access the same
shared filesystem through different mount points, the application
launcher may contain:

```bash
PYARGS="$PYARGS --datadir=/opt/caesar-rest/data"
PYARGS="$PYARGS --jobdir=/opt/caesar-rest/jobs"
PYARGS="$PYARGS --modeldir=/opt/caesar-rest/models"
```

while the Slurm environment accesses the corresponding directories
through `/storage/caesar-rest/`.

These paths are illustrative and must resolve to the same underlying
data. They must not refer to independent copies of the scientific
directories.

When possible, using identical mount paths on the application
and cluster hosts simplifies deployment and container configuration.

For Pipeline V2 deployments, also configure the persistent
artifact-retention paths as described in
[Pipeline artifact retention](artifact-retention.md).

See [Slurm deployment](slurm.md) for the complete scheduler
configuration and shared storage requirements.

#### Configure the Slurm batch execution environment

Scientific jobs execute on Slurm compute nodes, which may provide
a different software environment from the CAESAR-REST application
host.

Configure the batch execution environment according to the
software installation of the target cluster.

The execution environment configuration is independent of the
Slurm REST authentication mechanism.

##### Option A: Existing standalone Slurm installation

For installations where the system Python and Singularity
runtime are already available to batch jobs, use the default
execution environment:

```bash
# - Slurm execution environment
SLURM_MODULE_INIT=""
SLURM_MODULE_PATHS=""
SLURM_MODULES=""

# - Slurm container runtime
SLURM_CONTAINER_EXECUTABLE="singularity"

# - Pipeline Python executable
PIPELINE_PYTHON_EXECUTABLE="/usr/bin/python3"
```

The empty module settings disable environment module
initialization.

The configured Python interpreter must still be compatible
with the staged execution infrastructure and standalone
Pipeline V2 worker.

##### Option B: Institutional cluster using environment modules

Some computing clusters provide supported Python and container
runtime installations through environment modules rather than
their default system software.

For example, a cluster providing Python 3.12.9 and Singularity
CE 4.3.1 through Environment Modules can be configured as follows:

```bash
# - Slurm execution environment
SLURM_MODULE_INIT="/etc/profile.d/modules.sh"
SLURM_MODULE_PATHS=""
SLURM_MODULES="Python-3.12.9,singularity-4.3.1"

# - Slurm container runtime
SLURM_CONTAINER_EXECUTABLE="/opt/tools/singularity-4.3.1/bin/singularity"

# - Pipeline Python executable
PIPELINE_PYTHON_EXECUTABLE="/opt/compilers/Python/Python-3.12.9/bin/python3"
```

Adapt the module initialization script, module names, software
versions, and executable paths to the actual cluster environment.

The module initialization script must be available on the Slurm
compute nodes.

If additional module search directories are required, configure
them as a colon-separated list:

```bash
SLURM_MODULE_PATHS="/opt/site/modules:/opt/science/modules"
```

Leave this variable empty when the initialization script already
provides access to the required software modules.

##### Pass the execution environment options to CAESAR-REST

For either deployment configuration, append the following options
to the existing application arguments:

```bash
# - Slurm execution environment
PYARGS="$PYARGS --slurm_module_init=$SLURM_MODULE_INIT"
PYARGS="$PYARGS --slurm_module_paths=$SLURM_MODULE_PATHS"
PYARGS="$PYARGS --slurm_modules=$SLURM_MODULES"
PYARGS="$PYARGS --slurm_container_executable=$SLURM_CONTAINER_EXECUTABLE"

# - Pipeline Python executable
PYARGS="$PYARGS --pipeline_python_executable=$PIPELINE_PYTHON_EXECUTABLE"
```

If the pipeline Python executable option is already present in
the launcher, update its existing configuration rather than
adding a duplicate argument.

The variable assignments above follow the launcher's existing
`PYARGS` string convention and assume that configured values
do not contain whitespace requiring additional argument quoting.

The `--option=value` syntax permits empty string values to be
passed for unused module configuration options.

The module initialization and module loading commands are
generated automatically by CAESAR-REST and executed inside
submitted Slurm batch jobs.

Do not load remote cluster software modules directly in
`launch_app.sh` on the CAESAR-REST application host.

The launcher must continue to activate the local Python
environment required by CAESAR-REST and uWSGI.

The cluster-side Python interpreter configured through
`--pipeline_python_executable` is a separate setting.

##### Validate the execution environment

During application initialization, CAESAR-REST validates the
configured module names, module initialization path, additional
module search paths, and container executable syntax.

Remote files are not required to exist on the application host.

The availability of the software environment is verified when
the submitted batch job executes on the compute node.

Module initialization and module loading failures terminate
the batch job before scientific execution begins.

For Pipeline V2, the standalone worker inherits the initialized
software environment and the trusted container executable
configuration.

Before deploying scientific workloads, test the configured
environment in a non-interactive cluster shell and subsequently
inside a real Slurm batch job.

See [Slurm batch execution environment](slurm.md#slurm-batch-execution-environment)
for configuration requirements, verification procedures, and
troubleshooting.

These execution environment options apply only to the submitting
REST application. They must not be added to the standalone
job-monitoring service arguments.

#### Select the Slurm authentication credentials

CAESAR-REST automatically selects the authentication provider
according to the configured credentials:

1. A specified JWT signing key takes precedence.
2. If no signing key is specified, an explicitly configured
   token file is used.
3. If neither is specified, JWTs are obtained through SSH.

Choose one of the following authentication configurations.

##### Option A: Local JWT signing

For a trusted Slurm installation where CAESAR-REST is authorized
to access the HS256 signing key, add:

```bash
# - Local Slurm JWT signing
SLURM_KEYFILE="/SECURE/PATH/slurm_jwt_hs256.key"

PYARGS="$PYARGS --slurm_keyfile=$SLURM_KEYFILE"
```

Existing installations using this option do not require changes
to their authentication configuration.

The cluster signing key must be protected against unauthorized
access.

##### Option B: SSH-based token acquisition

For an external Slurm cluster where the signing key remains
under the control of the cluster administrator, add:

```bash
# - SSH frontend connection
SLURM_SSH_HOST="frontend.cluster.example.org"
SLURM_SSH_PORT=22
SLURM_SSH_USER="$SLURM_USER"
SLURM_SSH_KEY="/home/caesar/.ssh/id_ed25519_slurm"
SLURM_SSH_KNOWN_HOSTS="/home/caesar/.ssh/known_hosts"
SLURM_SSH_TIMEOUT=15

# - JWT lifecycle
SLURM_TOKEN_LIFESPAN=3600
SLURM_TOKEN_REFRESH_MARGIN=120

# - SSH authentication arguments
PYARGS="$PYARGS --slurm_ssh_host=$SLURM_SSH_HOST"
PYARGS="$PYARGS --slurm_ssh_port=$SLURM_SSH_PORT"
PYARGS="$PYARGS --slurm_ssh_user=$SLURM_SSH_USER"
PYARGS="$PYARGS --slurm_ssh_key=$SLURM_SSH_KEY"
PYARGS="$PYARGS --slurm_ssh_known_hosts=$SLURM_SSH_KNOWN_HOSTS"
PYARGS="$PYARGS --slurm_ssh_timeout=$SLURM_SSH_TIMEOUT"
PYARGS="$PYARGS --slurm_token_lifespan=$SLURM_TOKEN_LIFESPAN"
PYARGS="$PYARGS --slurm_token_refresh_margin=$SLURM_TOKEN_REFRESH_MARGIN"
```

Do not include a nonempty `--slurm_keyfile` or
`--slurm_token_file` argument in this configuration.

CAESAR-REST connects to the SSH frontend as the configured
Slurm user, obtains a JWT using `scontrol token`, and caches
the token for subsequent REST operations.

Tokens are renewed automatically on demand before expiration.

The SSH frontend and the Slurm REST service may use different
hostnames.

The SSH private key and verified `known_hosts` file must be
accessible to the operating-system account running uWSGI.

For instructions on generating SSH credentials, configuring
restricted remote access, and verifying the frontend host key,
see [SSH-based token acquisition](slurm.md#ssh-based-token-acquisition).

##### Option C: Externally issued JWT

For manual testing or integration with an external
credential-management service, add:

```bash
SLURM_TOKEN_FILE="/SECURE/PATH/slurm.token"

PYARGS="$PYARGS --slurm_token_file=$SLURM_TOKEN_FILE"
```

Do not configure `--slurm_keyfile` when using this mechanism.

The token file must contain a valid JWT for the configured
Slurm user and must be replaced externally before another
token is required.

CAESAR-REST does not generate replacement tokens in this
configuration.

#### Verify authentication initialization

At startup, CAESAR-REST validates the selected authentication
provider and obtains an initial JWT.

The application logs report the selected authentication provider.

For local JWT signing:

```text
Slurm authentication mode: local_key
```

For externally issued JWT files:

```text
Slurm authentication mode: static_token
```

For SSH-based token acquisition:

```text
Slurm authentication mode: ssh
```

If the selected provider cannot obtain a usable token,
application initialization fails.

An invalid configured signing key does not trigger an
automatic fallback to SSH authentication.

When using multiple uWSGI workers, JWT caches are local to
each process. Token acquisition and renewal are synchronized
between threads within a process.

The standalone job monitor must use consistent Slurm
connection and authentication settings, as described in
[Job monitoring](job-monitoring.md).

Slurm execution authentication is independent of the
Keycloak/OIDC authentication used to protect the public
CAESAR-REST API.

Do not store signing keys, SSH private keys, or externally
issued JWTs in shared scientific storage or expose them
through application logs.

### Run uWSGI as a systemd service

The following example defines `/etc/systemd/system/caesar-rest.service` to start the CAESAR-REST application through `launch_app.sh`. Replace `/opt/caesar-rest` with the actual deployment directory, ensure that the launcher is executable, and configure the launcher with the correct uWSGI executable, WSGI entry point, application arguments and socket settings. The socket directory must exist and have suitable permissions before the service starts.

```ini
[Unit]
Description=CAESAR-REST web application
After=network.target mongod.service caesar-rest-jobmonitor.service
ConditionPathExists=/opt/caesar-rest/launch_app.sh

[Service]
Type=simple
User=caesar
Group=caesar
WorkingDirectory=/opt/caesar-rest
ExecStart=/opt/caesar-rest/launch_app.sh
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

The systemd service runs `launch_app.sh` as the `caesar` user. The launcher prepares the application arguments and starts uWSGI directly. The `ExecStart` and `ConditionPathExists` paths must reference the same executable script. The `After=` directive establishes startup ordering but does not guarantee that dependent services are ready. Adjust the service dependencies and restart policy to your deployment.

After installing or modifying the service file:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now caesar-rest.service
sudo systemctl status caesar-rest.service
sudo journalctl -u caesar-rest.service -n 100 --no-pager
```

Use `sudo systemctl restart caesar-rest.service` after subsequent runtime configuration changes. A custom Nginx systemd unit is normally unnecessary when Nginx is installed from supported distribution packages.

## 3. Enable Keycloak/OIDC authentication

Keycloak is configured separately in the [authentication](authentication.md) guide, which covers the `caesar` realm, the confidential `caesar-rest` client, and client redirects. To enable authentication, add the following statements to `launch_app.sh` **after the existing** `PYARGS` **assignments and before the** `exec` **command that starts uWSGI**:

```bash
# Add authentication options to the launcher
PYARGS="$PYARGS --aai"
PYARGS="$PYARGS --secretfile=/SECURE/PATH/client_secrets.json"
PYARGS="$PYARGS --openid_realm=caesar"
```

The `--aai` option enables application authentication. The client-secrets JSON file must contain the credentials and provider settings required by the installed `flask-oidc-ex` integration. Use the generated secret of the **confidential** Keycloak client named `caesar-rest`, not the public Insomnia test client. Restrict file permissions to the application account and do not commit the file, access tokens or client secrets to Git.

With authentication enabled, browser login redirects to Keycloak and returns through `/oidc_callback`. Protected REST API requests must provide an OAuth access token through `Authorization: Bearer ...`; they should not rely on browser-session redirection. A user's successful authentication does not in itself grant access to another user's datasets or jobs.

**Session security:** Configure Flask with a strong, persistent deployment-specific `SECRET_KEY`. Do not use a hardcoded or ephemeral default. Deploy over HTTPS and review secure session-cookie settings for your environment.

## 4. Configure HTTPS with Nginx

Nginx terminates HTTPS on the CAESAR-REST endpoint (example port `8444`) and passes requests to the local uWSGI socket. In the example Keycloak installation, the authentication service uses port `8443` on the same hostname. The same TLS certificate may be used for both virtual hosts when its Subject Alternative Name (SAN) covers that hostname; the port is not part of certificate hostname matching. If the services use different names, supply certificates covering the corresponding DNS names.

Create `/etc/nginx/sites-available/caesar-rest.conf`, replacing `server.example.org`, the certificate paths if necessary, and the uWSGI socket path:

```nginx
server {
    listen 8444 ssl;
    server_name server.example.org;

    ssl_certificate /etc/caesar-pki/keycloak/keycloak.crt;
    ssl_certificate_key /etc/caesar-pki/keycloak/keycloak.key;
    ssl_protocols TLSv1.2 TLSv1.3;

    client_max_body_size 1000M;
    sendfile on;
    keepalive_timeout 0;

    location / {
        include uwsgi_params;
        uwsgi_param HTTPS on;
        uwsgi_param UWSGI_SCHEME https;
        uwsgi_param HTTP_X_FORWARDED_PROTO https;
        uwsgi_param HTTP_X_FORWARDED_HOST $http_host;
        uwsgi_param HTTP_HOST $http_host;

        uwsgi_pass unix:/opt/caesar-rest/run/caesar-rest.sock;
    }
}
```

The `uwsgi_param` directives preserve the external HTTPS scheme, hostname and port when forwarding requests from Nginx to Flask through the local uWSGI socket. This is particularly important when using OpenID Connect authentication, because the application must generate externally valid URLs, including the browser authentication callback:

```text
https://server.example.org:8444/oidc_callback
```

The callback URL must match the redirect URI configured for the confidential `caesar-rest` client in Keycloak. See [Keycloak and OpenID Connect authentication](authentication.md) for the corresponding client configuration.

Ensure that the Nginx worker can access the Unix socket without granting unnecessary filesystem permissions. The TLS certificate and private key are installed on the Nginx host; client systems must trust the issuing CA as applicable.

On Ubuntu with `sites-available` / `sites-enabled`:

```bash
sudo ln -s /etc/nginx/sites-available/caesar-rest.conf \
  /etc/nginx/sites-enabled/caesar-rest.conf
sudo nginx -t
sudo systemctl reload nginx
```

If your distribution uses `/etc/nginx/conf.d/`, use that configuration mechanism instead. Open TCP port `8444` only to the intended clients. The application should then be reachable at `https://server.example.org:8444/` (using your actual hostname).

**Alternative topologies:** The legacy guide also illustrated Nginx forwarding to multiple backends and containerized deployments. Those are possible alternatives, but they require topology-specific socket/proxy configuration, TLS handling and security review; the single-host uWSGI example above does not validate them.

## 5. Configure Python TLS trust for OIDC

CAESAR-REST communicates with Keycloak over HTTPS to obtain OIDC metadata and perform authentication-related requests. When Keycloak uses an internal CA, install the independently verified public CA certificate into the trust store on the CAESAR-REST host as described in [the authentication guide](authentication.md). Never distribute the CA signing key or the server private key to application clients.

The same Python TLS trust configuration may also be required when
CAESAR-REST connects to a Slurm REST endpoint over HTTPS.

If the Slurm endpoint uses a certificate issued by an institutional
or private CA, install the independently verified public CA
certificate in the trust store used by the application process.

The Slurm REST client uses Python `requests` for HTTPS communication.

Ensure that the CA bundle available to `requests` includes the
trusted CA certificates. Do not disable certificate verification
to work around an untrusted Slurm endpoint.

The standalone job monitor must use the same appropriate TLS
trust configuration when accessing that endpoint.

### Configure the `httplib2` CA bundle

The CAESAR-REST OIDC dependency stack includes `flask-oidc-ex`, `oauth2client` and `httplib2`. In an observed deployment using `httplib2` 0.22.0, Python selected the `certifi` certificate bundle rather than the Ubuntu system CA bundle, resulting in `SSLCertVerificationError: unable to get local issuer certificate` even though system OpenSSL and `curl` worked.

When this issue affects the installed Python environment, point `httplib2` to the system CA bundle:

```bash
# Use the system CA bundle, including the trusted internal CA
export REQUESTS_CA_BUNDLE="/etc/ssl/certs/ca-certificates.crt"
export SSL_CERT_FILE="/etc/ssl/certs/ca-certificates.crt"
export HTTPLIB2_CA_CERTS="/etc/ssl/certs/ca-certificates.crt"
```

These variables configure certificate trust for Python HTTPS clients, including `requests`, OpenSSL-based clients and `httplib2`. When using the Bash launcher described in Section 2, place these exports in `launch_app.sh` before the command that starts uWSGI. The system CA bundle must already contain the trusted internal CA certificate, as explained in the [Keycloak authentication](authentication.md) guide.

Test from the **same Python environment** used by the running application, substituting the actual Keycloak hostname. Before running this test in an interactive shell, export the certificate environment variables shown above; variables configured only in launch_app.sh or systemd are not automatically inherited by your interactive shell:

```bash
export KEYCLOAK_HOSTNAME="server.example.org"
python - <<'PY'
import os
import httplib2

url = f"https://{os.environ['KEYCLOAK_HOSTNAME']}:8443/realms/caesar/.well-known/openid-configuration"
response, _ = httplib2.Http().request(url)
print('CA bundle:', httplib2.CA_CERTS)
print('HTTP status:', response.status)
PY
```

The expected result is HTTP `200`. A successful command-line test does not establish that the same environment variables are present inside a systemd-managed service.

### Persist Python TLS trust in the application service

The certificate environment variables must be available to the CAESAR-REST Python process before the OIDC libraries are initialized.

For the launcher-based deployment described in Section 2, the recommended approach is to export these variables directly in `launch_app.sh`, before executing uWSGI. Since the launcher is executed by systemd, the environment variables are inherited by the uWSGI process and its Python application.

Alternatively, the same settings can be configured directly in the systemd service or a systemd drop-in:

```ini
[Service]
Environment="REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt"
Environment="SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt"
Environment="HTTPLIB2_CA_CERTS=/etc/ssl/certs/ca-certificates.crt"
```

Only one configuration approach is necessary. There is no need to define the same environment variables in both the launcher and the systemd unit.

After modifying `launch_app.sh`, restart the application service:

```bash
sudo systemctl restart caesar-rest.service
```

If you modify the systemd unit or a drop-in instead, first reload the systemd configuration:

```bash
sudo systemctl daemon-reload
sudo systemctl restart caesar-rest.service
```

Never disable TLS certificate verification as a production workaround. Install the correct trusted CA certificate and ensure the Python process uses the appropriate CA bundle.

## 6. Verify the deployed web application

1. Confirm that `sudo nginx -t` passes, the uWSGI service is active,
   and Nginx can connect to the Unix socket.
2. Verify that the running uWSGI process received the expected
   CAESAR-REST application arguments.
3. For Slurm deployments, confirm that the selected REST hostname,
   port, protocol, and API version match the intended scheduler.
4. For Slurm deployments, confirm that the expected authentication
   provider is selected and that application initialization succeeds.
5. For SSH-based authentication, verify that the service account
   can obtain JWT credentials without interactive authentication.
6. Verify Slurm REST authentication and token renewal or replacement,
   according to the selected provider, without exposing credentials
   in application logs.
7. Visit `https://server.example.org:8444/`, substituting the actual
   CAESAR-REST hostname, and verify the server certificate and
   page load.
8. With `--aai` enabled, test browser login through Keycloak and
   the `/oidc_callback` return route.
9. With `--aai` enabled, obtain an access token using an authorized
   Keycloak client and call a protected API endpoint with
   `Authorization: Bearer ...`; verify that a request without a
   token is rejected.
10. When application authentication is enabled, confirm that users
    cannot access datasets or jobs owned by other users without
    authorization.
11. For Slurm deployments, submit a minimal batch test job and
    verify that the configured execution backend receives the job.
12. When environment modules are configured, verify that the
    submitted batch job initializes the module system and loads
    the requested software modules successfully.
13. Confirm that the configured container runtime and, for staged
    execution, the configured Python interpreter are available
    within the actual compute-node batch environment.
14. Verify that the execution identity can access the required
    scientific container images and shared storage directories.
15. Submit a small scientific test job and verify that scientific
    execution completes successfully.
16. Confirm that the independent job monitor updates its execution
    state and that the expected output products are accessible
    through CAESAR-REST.

See [authentication end-to-end verification](authentication.md#4-end-to-end-verification),
[Slurm deployment](slurm.md), and
[Job monitoring](job-monitoring.md) for further details.

## References

- [CAESAR-REST installation](../installation.md)
- [Keycloak and OpenID Connect authentication](authentication.md)
- [uWSGI configuration example](https://github.com/inaf-oact-ai/caesar-rest/blob/devel/config/uwsgi/uwsgi.ini)
- [Original README deployment instructions](../archive/ORIGINAL_README.md)
- [Slurm deployment and authentication](slurm.md)
- [Job monitoring service](job-monitoring.md)
