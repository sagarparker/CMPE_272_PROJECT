#!/usr/bin/env python3
"""Repeatable Azure VM provisioning and Compose deployment. Uses az, ssh and public HTTPS Git."""
import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / 'infra/deploy/runtime/azure-state.json'
REMOTE = '/opt/mediamesh'


def run(args, capture=False, **kwargs):
    return subprocess.run([str(a) for a in args], check=True, text=True,
                          stdout=subprocess.PIPE if capture else None, **kwargs).stdout


def az(*args):
    operation = ' '.join(str(a) for a in args[:next((i for i, a in enumerate(args) if str(a).startswith('--')), len(args))])
    print(f'[Azure] {operation} — waiting for completion...', flush=True)
    return json.loads(run(['az', *args, '--output', 'json', '--only-show-errors'], capture=True) or 'null')


def read_env(path):
    """Read dotenv data without sourcing it or expanding shell commands/variables."""
    if not Path(path).is_file():
        raise ValueError(f'Deployment env file not found: {path}. Copy .env.deploy.example to .env.deploy and fill it in.')
    values = {}
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('export '):
            line = line[7:].lstrip()
        key, separator, raw = line.partition('=')
        key = key.strip()
        if not separator or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
            raise ValueError(f'Invalid .env assignment at line {number}')
        lexer = shlex.shlex(raw, posix=True)
        lexer.whitespace_split = True
        lexer.commenters = '#'
        try:
            parts = list(lexer)
        except ValueError:
            raise ValueError(f'Invalid .env quoting at line {number}') from None
        if len(parts) > 1:
            raise ValueError(f'Quote values containing spaces at .env line {number}')
        values[key] = parts[0] if parts else ''
    return values


CONFIG_KEYS = {
    'subscription': 'AZURE_SUBSCRIPTION', 'resource_group': 'AZURE_RESOURCE_GROUP',
    'location': 'AZURE_LOCATION', 'vm_name': 'AZURE_VM_NAME', 'dns_label': 'AZURE_DNS_LABEL',
    'storage_account': 'AZURE_STORAGE_ACCOUNT', 'container': 'AZURE_STORAGE_CONTAINER',
    'admin_email': 'ADMIN_EMAIL', 'certificate_email': 'ACME_EMAIL',
    'ssh_key': 'AZURE_SSH_KEY',
    'ssh_user': 'AZURE_SSH_USER', 'vm_size': 'AZURE_VM_SIZE',
    'search_min_similarity': 'ML_SEARCH_MIN_SIMILARITY', 'request_timeout': 'ML_REQUEST_TIMEOUT',
}


def load_config(path):
    values = read_env(path)
    c = {key: values[variable] for key, variable in CONFIG_KEYS.items() if values.get(variable)}
    for key, default in {'location': 'swedencentral', 'ssh_key': '~/.ssh/mediamesh',
                         'ssh_user': 'azureuser', 'vm_size': 'Standard_B4as_v2', 'container': 'mediamesh',
                         'search_min_similarity': '0.67', 'request_timeout': '40s'}.items():
        c.setdefault(key, default)
    required = ['subscription', 'resource_group', 'location', 'vm_name', 'dns_label',
                'storage_account', 'admin_email', 'certificate_email', 'ssh_key']
    for key in required:
        if not c.get(key):
            raise ValueError(f'Missing deployment env setting: {CONFIG_KEYS[key]}')
    for key in ['resource_group', 'vm_name', 'dns_label', 'storage_account']:
        if not re.fullmatch(r'[a-z][a-z0-9-]{2,62}', c[key]):
            raise ValueError(f'Invalid {CONFIG_KEYS[key]}')
    if not re.fullmatch(r'[a-z0-9]{3,24}', c['storage_account']):
        raise ValueError('Storage account must be 3–24 lowercase letters/digits')
    for name in ['admin_email', 'certificate_email']:
        if not re.fullmatch(r'[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', c[name]):
            raise ValueError(f'Invalid {CONFIG_KEYS[name]} in deployment env file')
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9]|-(?!-)){1,61}[a-z0-9]', c['container']):
        raise ValueError('Invalid AZURE_STORAGE_CONTAINER')
    try:
        valid_similarity = -1 <= float(c['search_min_similarity']) <= 1
    except ValueError:
        valid_similarity = False
    if not valid_similarity:
        raise ValueError('ML_SEARCH_MIN_SIMILARITY must be a number between -1 and 1')
    if not re.fullmatch(r'[1-9][0-9]*(?:ms|s)', c['request_timeout']):
        raise ValueError('ML_REQUEST_TIMEOUT must be a positive duration, e.g. 40s or 1500ms')
    c['ssh_key'] = str(Path(c['ssh_key']).expanduser().resolve())
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', c['ssh_user']):
        raise ValueError('Invalid SSH username')
    return c


def deployment_credentials(path):
    values = read_env(path)
    credentials = {}
    for name in ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'ML_OPENROUTER_API_KEY']:
        value = values.get(name, '')
        if not value or any(ch in value for ch in "\n\r'\\"):
            raise ValueError(f'{name} must be set in the deployment env file, on one line without single quotes or backslashes')
        credentials[name] = value
    token = values.get('HF_TOKEN', '')
    if any(ch in token for ch in "\n\r'\\"):
        raise ValueError('HF_TOKEN must be a single-line token without single quotes or backslashes')
    credentials['HF_TOKEN'] = token
    return credentials


def save_state(s):
    STATE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = STATE.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(s, indent=2) + '\n')
    temporary.chmod(0o600)
    temporary.replace(STATE)


def state(c):
    if not STATE.exists():
        raise ValueError('No saved deployment state. Run ./deploy first; do not delete state for an existing deployment.')
    s = json.loads(STATE.read_text())
    s.pop('_observed_vm_size', None)  # Never use a persisted observation as current Azure state.
    if any(s.get(k) != c[k] for k in ['subscription', 'resource_group', 'vm_name']):
        raise ValueError('Saved state belongs to another deployment; use its matching config')
    for key in ['storage_account', 'container', 'dns_label', 'location']:
        if key in s and s[key] != c[key]:
            raise ValueError(f'{CONFIG_KEYS[key]} differs from saved infrastructure. Use the original setting; infrastructure migration is not automatic.')
    # Saved state identifies infrastructure; current local settings control runtime configuration.
    for key in ['admin_email', 'certificate_email', 'ssh_key', 'ssh_user']:
        s[key] = c[key]
    s['search_min_similarity'] = c.get('search_min_similarity', '0.67')
    s['request_timeout'] = c.get('request_timeout', '40s')
    return s


def refresh_connection(s):
    """Recover addresses from Azure after interrupted provisioning or VM recreation."""
    vms = az('vm', 'list', '--subscription', s['subscription'],
             '--resource-group', s['resource_group'], '--show-details')
    vm = next((vm for vm in vms if vm['name'] == s['vm_name']), None)
    if vm is None:
        s.pop('_observed_vm_size', None)
        s.pop('host', None)
        s.pop('domain', None)
        s['provisioned'] = False
        save_state(s)
        return False
    if not vm.get('publicIps') or not vm.get('fqdns'):
        raise ValueError('VM exists but has no public IP/DNS yet. It may still be provisioning; retry when Azure finishes.')
    s.update(host=vm['publicIps'], domain=vm['fqdns'])
    s['_observed_vm_size'] = vm.get('hardwareProfile', {}).get('vmSize')
    s['power_state'] = vm.get('powerState', '')
    s['nic_ids'] = [nic['id'] for nic in vm.get('networkProfile', {}).get('networkInterfaces', [])]
    if vm.get('id'):
        s['vm_id'] = vm['id']
    save_state(s)
    return True


def ssh(s, command, **kwargs):
    if not s.get('host'):
        raise ValueError('VM address is missing from incomplete provisioning state. Run ./deploy to resume setup.')
    return run(['ssh', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=15',
                '-i', s['ssh_key'], f"{s['ssh_user']}@{s['host']}", command], **kwargs)


def published_release():
    if run(['git', 'status', '--porcelain', '--untracked-files=normal'], capture=True, cwd=ROOT).strip():
        raise ValueError('Commit intended source changes first. Only the committed release is deployed.')
    branch = run(['git', 'branch', '--show-current'], capture=True, cwd=ROOT).strip()
    if branch != 'main':
        raise ValueError('Deploy from main: git switch main, then git pull --ff-only origin main.')
    repository = run(['git', 'remote', 'get-url', 'origin'], capture=True, cwd=ROOT).strip()
    repository = re.sub(r'^git@github.com:', 'https://github.com/', repository)
    if not re.fullmatch(r'https://github.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('origin must point to a public GitHub repository without embedded credentials')
    revision = run(['git', 'rev-parse', 'HEAD'], capture=True, cwd=ROOT).strip()
    # Check publication anonymously against the same HTTPS repository the VM uses.
    refs = run(['git', '-c', 'credential.helper=', 'ls-remote', repository, 'refs/heads/main'], capture=True, cwd=ROOT)
    if revision not in [line.split()[0] for line in refs.splitlines()]:
        raise ValueError('Local main must match published origin/main. Push your main commit or pull --ff-only origin main before deploying.')
    return repository, revision


def checkout_release(s, repository, revision):
    mirror = f'{REMOTE}/repository.git'
    release = f'{REMOTE}/releases/{revision}'
    ssh(s, 'set -eu; export GIT_TERMINAL_PROMPT=0; '
        f'mkdir -p {REMOTE}/releases {REMOTE}/shared; chmod 700 {REMOTE}/shared; '
        f'if [ ! -d {mirror} ]; then git -c credential.helper= clone --mirror '
        f'{shlex.quote(repository)} {mirror}; fi; '
        f'git --git-dir={mirror} remote set-url origin {shlex.quote(repository)}; '
        f'git -c credential.helper= --git-dir={mirror} fetch --prune origin; '
        f'if [ ! -d {release} ]; then git --git-dir={mirror} worktree add --detach '
        f'{release} {revision}; fi; '
        f'test "$(git -C {release} rev-parse HEAD)" = {shlex.quote(revision)}')


def vm_resource_id(config):
    return (f"/subscriptions/{config['subscription']}/resourceGroups/{config['resource_group']}"
            f"/providers/Microsoft.Compute/virtualMachines/{config['vm_name']}")


def verify_created_vm(config):
    identifier = vm_resource_id(config)
    print(f"[Azure] Verifying VM {config['vm_name']} in {config['resource_group']}", flush=True)
    az('vm', 'wait', '--ids', identifier, '--created', '--interval', '10', '--timeout', '600')
    vm = az('vm', 'show', '--ids', identifier, '--show-details')
    if (vm.get('id', '').lower() != identifier.lower()
            or vm.get('provisioningState') != 'Succeeded'
            or not vm.get('hardwareProfile', {}).get('vmSize')
            or not vm.get('identity', {}).get('principalId')):
        raise ValueError('Azure did not confirm the expected VM as successfully provisioned. Check resource group Deployments/Activity log; setup is not complete.')
    return vm


def provision(c):
    # An explicit subscription is passed on every resource command. Never touch the old VM.
    subscription = az('account', 'show', '--subscription', c['subscription'])['id']
    c['subscription'] = subscription
    scope = ['--subscription', subscription]
    if not Path(c['ssh_key']).is_file() or not Path(c['ssh_key'] + '.pub').is_file():
        raise ValueError('Generate the dedicated SSH key and .pub file first (see guide)')
    exists = az('group', 'exists', '--name', c['resource_group'], *scope)
    if exists and not STATE.exists():
        raise ValueError('Resource group already exists without local state. Choose a NEW group; existing deployments are protected.')
    if STATE.exists():
        state(c)
    az('group', 'create', '--name', c['resource_group'], '--location', c['location'],
       '--tags', 'project=mediamesh-script', *scope)
    # Save progress so provisioning can be retried after quota/IAM/network failures.
    save_state(c)
    common = ['--resource-group', c['resource_group'], *scope]
    az('network', 'nsg', 'create', '--name', 'mediamesh-nsg', *common)
    for priority, name, port, source in [(100, 'SSH', '22', '*'),
                                         (110, 'HTTP', '80', '*'), (120, 'HTTPS', '443', '*')]:
        az('network', 'nsg', 'rule', 'create', '--nsg-name', 'mediamesh-nsg',
           '--name', name, '--priority', str(priority), '--access', 'Allow',
           '--protocol', 'Tcp', '--direction', 'Inbound', '--source-address-prefixes', source,
           '--destination-port-ranges', port, *common)
    vms = az('vm', 'list', *common)
    if not any(v['name'] == c['vm_name'] for v in vms):
        az('vm', 'create', '--name', c['vm_name'], '--image', 'Ubuntu2404',
           '--size', c['vm_size'], '--admin-username', c['ssh_user'],
           '--authentication-type', 'ssh', '--ssh-key-values', Path(c['ssh_key'] + '.pub').read_text().strip(),
           '--assign-identity', '--nsg', 'mediamesh-nsg', '--public-ip-sku', 'Standard',
           '--public-ip-address-allocation', 'Static', '--public-ip-address-dns-name', c['dns_label'],
           '--storage-sku', 'StandardSSD_LRS', '--os-disk-size-gb', '100', *common)
    vm = verify_created_vm(c)
    c.update(host=vm['publicIps'], domain=vm['fqdns'])
    if not c.get('host') or not c.get('domain'):
        raise ValueError('VM has no public IP/DNS yet; retry when provisioning completes')
    save_state(c)
    az('storage', 'account', 'create', '--name', c['storage_account'], '--sku', 'Standard_LRS',
       '--kind', 'StorageV2', '--https-only', 'true', '--min-tls-version', 'TLS1_2',
       '--allow-blob-public-access', 'false', '--allow-shared-key-access', 'false', *common)
    account = az('storage', 'account', 'show', '--name', c['storage_account'], *common)
    # Management-plane container creation requires no storage keys or operator data role.
    az('storage', 'container-rm', 'create', '--storage-account', c['storage_account'],
       '--name', c['container'], '--public-access', 'off', *common)
    container_scope = account['id'] + '/blobServices/default/containers/' + c['container']
    for role, role_scope in [('Storage Blob Data Contributor', container_scope),
                             ('Storage Blob Delegator', account['id'])]:
        existing = az('role', 'assignment', 'list', '--scope', role_scope, *scope)
        if not any(r['principalId'] == vm['identity']['principalId'] and r['roleDefinitionName'] == role for r in existing):
            az('role', 'assignment', 'create', '--assignee-object-id', vm['identity']['principalId'],
               '--assignee-principal-type', 'ServicePrincipal', '--role', role, '--scope', role_scope, *scope)
    # Set CORS through ARM; no account keys or operator Blob data permissions needed.
    url = 'https://management.azure.com' + account['id'] + '/blobServices/default?api-version=2023-05-01'
    properties = {}
    properties['cors'] = {'corsRules': [{'allowedOrigins': ['https://' + c['domain']],
        'allowedMethods': ['GET', 'HEAD', 'PUT', 'OPTIONS'],
        'allowedHeaders': ['content-type', 'if-none-match', 'x-ms-blob-type', 'x-ms-version', 'range'],
        'exposedHeaders': ['ETag'], 'maxAgeInSeconds': 300}]}
    properties['deleteRetentionPolicy'] = {'enabled': True, 'days': 7}
    properties['isVersioningEnabled'] = True
    az('rest', '--method', 'put', '--url', url, '--body', json.dumps({'properties': properties}))
    if not refresh_connection(c):
        raise ValueError('VM is absent from Azure after creation. Setup is incomplete. Check the resource group Deployments/Activity log for creation failures or deletion events, then rerun ./deploy. Do not run clean.')
    c['provisioned'] = True
    save_state(c)
    print(f"Provisioned https://{c['domain']}. Google OAuth redirect URI:\n"
          f"https://{c['domain']}/auth/realms/mediamesh/broker/google/endpoint")
    print('Next: configure Google OAuth, then run the deploy command.')


def sync_runtime(s, credentials):
    runtime = {**credentials, 'ADMIN_EMAIL': s['admin_email'], 'ACME_EMAIL': s['certificate_email'],
               'ML_SEARCH_MIN_SIMILARITY': s.get('search_min_similarity', '0.67'),
               'ML_REQUEST_TIMEOUT': s.get('request_timeout', '40s')}
    for name in ['ADMIN_EMAIL', 'ACME_EMAIL']:
        if not re.fullmatch(r'[a-zA-Z0-9._+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}', runtime[name]):
            raise ValueError(f'Invalid {name} in deployment env file')
    # stdin to SSH, never command arguments, logs, Git, or shell history.
    update = """import pathlib, os, shlex
os.umask(0o077)
p = pathlib.Path('/opt/mediamesh/shared/runtime/deploy.env')
values = dict(line.split('=', 1) for line in p.read_text().splitlines() if '=' in line)
incoming = CREDENTIALS
if any(shlex.split(values.get(k, "''"))[0:1] != shlex.split(incoming[k])[0:1]
       for k in ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET']):
    p.with_name('google-update-pending').touch()
values.update(incoming)
temporary = p.with_suffix('.env.tmp')
temporary.write_text(''.join(k + '=' + v + '\\n' for k, v in values.items()))
temporary.chmod(0o600)
temporary.replace(p)
""".replace('CREDENTIALS', repr({k: "'" + v + "'" for k, v in runtime.items()}))
    ssh(s, 'python3 -', input=update)


def sync_google(s, release):
    # Existing realms skip import. Retry a pending credential update until it succeeds.
    print('[Deploy] Checking Google sign-in configuration', flush=True)
    script = """import importlib.util, json, os, pathlib, shlex, subprocess, time, urllib.error
runtime = pathlib.Path('/opt/mediamesh/shared/runtime')
pending = runtime / 'google-update-pending'
if pending.exists():
    values = {}
    for line in (runtime / 'deploy.env').read_text().splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            tokens = shlex.split(value)
            values[key] = tokens[0] if tokens else ''
    cid = subprocess.check_output(['sudo', './infra/deploy/compose.sh', 'ps', '-q', 'keycloak'], text=True).strip()
    container = json.loads(subprocess.check_output(['sudo', 'docker', 'inspect', cid], text=True))[0]
    address = next(n['IPAddress'] for n in container['NetworkSettings']['Networks'].values() if n['IPAddress'])
    spec = importlib.util.spec_from_file_location('google_config', 'infra/deploy/configure-google.py')
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    for attempt in range(12):
        try:
            updater.configure('http://' + address + ':8080/auth', 'mediamesh', 'deployment-admin',
                              values['KEYCLOAK_ADMIN_PASSWORD'], values['GOOGLE_CLIENT_ID'],
                              values['GOOGLE_CLIENT_SECRET'], values['APP_DOMAIN'])
            pending.unlink()
            break
        except (urllib.error.URLError, TimeoutError):
            if attempt == 11:
                raise RuntimeError('Google provider update failed. Check internal Keycloak readiness and management credentials, then retry ./deploy configure.') from None
            time.sleep(5)
"""
    ssh(s, f'cd {release} && python3 -', input=script)


def deploy(s, credentials, source=None):
    repository, revision = source or published_release()
    release = f'{REMOTE}/releases/{revision}'
    ssh(s, 'sudo mkdir -p /opt/mediamesh && sudo chown "$(id -un):$(id -gn)" /opt/mediamesh')
    bootstrap = '''set -eu
if ! command -v git >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y git
fi
if ! sudo docker compose version >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl python3
  sudo install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo tee /etc/apt/keyrings/docker.asc >/dev/null
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu %s stable\\n' "$(dpkg --print-architecture)" "$VERSION_CODENAME" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
  sudo apt-get update
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
sudo systemctl enable --now docker
'''
    print('[Deploy] Installing/checking Git and Docker on the VM', flush=True)
    ssh(s, 'sh -s', input=bootstrap)
    print('[Deploy] Fetching the published main commit with Git', flush=True)
    checkout_release(s, repository, revision)
    prepare = ['python3', 'infra/deploy/prepare.py', '--domain', s['domain'], '--email', s['certificate_email'],
               '--admin-email', s['admin_email'], '--account', s['storage_account'], '--container', s['container']]
    print('[Deploy] Preparing persistent runtime configuration', flush=True)
    ssh(s, f'cd {release} && if [ ! -d {REMOTE}/shared/runtime ]; then '
           f'if [ -L infra/deploy/runtime ]; then rm infra/deploy/runtime; fi; '
           f'if [ ! -f infra/deploy/runtime/deploy.env ]; then {shlex.join(prepare)}; fi && '
           f'mv infra/deploy/runtime {REMOTE}/shared/runtime; fi && '
           f'ln -sfn {REMOTE}/shared/runtime infra/deploy/runtime')
    sync_runtime(s, credentials)
    print('[Deploy] Backing up existing databases before migrations', flush=True)
    # Start only PostgreSQL so redeploy also works after ./deploy stop.
    ssh(s, f'if [ -L {REMOTE}/current ]; then cd {REMOTE}/current; '
           f'sudo ./infra/deploy/compose.sh up -d --wait --wait-timeout 120 postgres && '
           f'sudo ./infra/deploy/backup.sh; fi')
    print('[Deploy] Building images sequentially, then waiting for service health (up to 20 minutes)', flush=True)
    ssh(s, f'cd {release} && sudo ./infra/deploy/compose.sh config --quiet && '
           'sudo ./infra/deploy/compose.sh --parallel 1 build && '
           'sudo ./infra/deploy/compose.sh up -d --wait --wait-timeout 1200 && '
           # nginx resolves backend/keycloak once at startup; recreated upstreams get new
           # IPs, so an unchanged frontend container would proxy to stale addresses (404s).
           'sudo ./infra/deploy/compose.sh restart frontend')
    sync_google(s, release)
    ssh(s, f'ln -sfn {release} {REMOTE}/current && cd {release} && sudo ./infra/deploy/compose.sh ps')
    print(f'Deployed {revision} to https://{s["domain"]}. Test Google login, upload, search and playback.')


def apply_vm_size(s, config):
    """Reconcile size only during an explicit deployment, never during stop/clean."""
    scope = ['--subscription', s['subscription'], '--resource-group', s['resource_group'], '--name', s['vm_name']]
    if not refresh_connection(s):
        raise ValueError('VM is missing; resizing was not attempted. Run ./deploy to recreate it. Do not run clean.')
    actual = s.get('_observed_vm_size')
    if not actual:
        raise ValueError('Azure returned no VM size. Resizing was not attempted; check the VM resource before retrying.')
    desired = config['vm_size']
    if actual != desired:
        print(f'[Deploy] Resizing VM from {actual} to {desired}; this temporarily deallocates the VM.', flush=True)
        az('vm', 'deallocate', *scope)
        az('vm', 'resize', *scope, '--size', desired)
        az('vm', 'start', *scope)
    elif s.get('power_state', '').lower() in ['vm deallocated', 'vm stopped']:
        print('[Deploy] Starting the existing stopped VM before SSH', flush=True)
        az('vm', 'start', *scope)
    s['vm_size'] = desired
    save_state(s)


def ensure_ssh_network(s):
    """Associate the intended NSG with the actual NIC, including reused NICs."""
    nsg = az('network', 'nsg', 'show', '--subscription', s['subscription'],
             '--resource-group', s['resource_group'], '--name', 'mediamesh-nsg')
    az('network', 'nsg', 'rule', 'create', '--subscription', s['subscription'],
       '--resource-group', s['resource_group'], '--nsg-name', 'mediamesh-nsg',
       '--name', 'SSH', '--priority', '100', '--access', 'Allow', '--protocol', 'Tcp',
       '--direction', 'Inbound', '--source-address-prefixes', '*', '--destination-port-ranges', '22')
    if not s.get('nic_ids'):
        raise ValueError('Azure returned no NIC for the VM; cannot verify SSH networking. Inspect the VM network interface in Azure.')
    for identifier in s['nic_ids']:
        nic = az('network', 'nic', 'show', '--ids', identifier)
        attached = (nic.get('networkSecurityGroup') or {}).get('id', '')
        if attached.lower() != nsg['id'].lower():
            print('[Deploy] Associating the deployment NSG with the VM network interface', flush=True)
            az('network', 'nic', 'update', '--ids', identifier, '--network-security-group', nsg['id'])


def wait_for_ssh(s):
    print(f"[Deploy] Waiting for SSH at {s['host']}:22 (up to 2 minutes)", flush=True)
    for attempt in range(12):
        result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=accept-new',
                                 '-o', 'ConnectTimeout=5', '-o', 'IdentitiesOnly=yes', '-i', s['ssh_key'],
                                 f"{s['ssh_user']}@{s['host']}", 'true'],
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if result.returncode == 0:
            return
        if 'Permission denied' in result.stderr:
            raise ValueError('SSH key authentication failed. If your key has a passphrase, run ssh-add with AZURE_SSH_KEY, then retry.')
        detail = (result.stderr or 'SSH returned no diagnostic output').strip()
        print(f'[SSH {attempt + 1}/12] {detail}', flush=True)
        if attempt < 11:
            time.sleep(5)
    raise ValueError(f'SSH connection failed to {s["host"]}:22. Last error: {detail}. No application deployment was started. Check VM boot/SSH service, NIC/subnet firewall rules and client network access; do not run clean.')


def clean(s, confirmed=False):
    """Erase this deployment's app data, without deleting its Azure infrastructure."""
    if not confirmed:
        raise ValueError('Clean deletes accounts, databases and active media. Run ./deploy clean --yes to perform it.')
    # Runtime is removed last. Its absence means a completed clean (or no deployment).
    present = ssh(s, f'test -f {REMOTE}/shared/runtime/deploy.env && echo yes || echo no', capture=True).strip()
    if present != 'yes':
        print('No runtime configuration remains; no cleanup needed. Run ./deploy to install fresh.')
        return
    locate = """from pathlib import Path
root = Path('/opt/mediamesh')
current = root / 'current'
if current.is_dir():
    print(current.resolve())
else:
    candidates = [p for p in (root / 'releases').iterdir() if (p / 'compose.deploy.yaml').is_file()]
    if not candidates:
        raise RuntimeError('No release available for cleanup')
    print(max(candidates, key=lambda p: p.stat().st_mtime))
"""
    release = ssh(s, 'python3 -', input=locate, capture=True).strip()
    if not re.fullmatch(re.escape(REMOTE) + r'/releases/[0-9a-f]{40}', release):
        raise ValueError('Unexpected release path; refusing cleanup')
    print('[Clean] Stopping application services', flush=True)
    ssh(s, f'cd {release} && sudo ./infra/deploy/compose.sh stop')
    print('[Clean] Deleting active media from this deployment container', flush=True)
    delete_media = """from mediamesh_ml.config import Settings
from mediamesh_ml.media import AzureBlobMediaSource
source = AzureBlobMediaSource(Settings())
container = source.client.get_container_client(source.container)
count = 0
for blob in container.list_blobs(name_starts_with='assets/'):
    container.delete_blob(blob.name, delete_snapshots='include')
    count += 1
print(f'Deleted {count} active media blobs.', flush=True)
"""
    ssh(s, f'cd {release} && sudo ./infra/deploy/compose.sh run --rm -T --no-deps --entrypoint python ml-worker -', input=delete_media)
    print('[Clean] Removing containers, database, metrics and runtime credentials', flush=True)
    ssh(s, f'set -eu; cd {release}; sudo ./infra/deploy/compose.sh down; '
           'for volume in mediamesh-deploy_postgres-data mediamesh-deploy_prometheus-data; do '
           'if sudo docker volume inspect "$volume" >/dev/null 2>&1; then sudo docker volume rm "$volume"; fi; done; '
           f'if [ -L {REMOTE}/current ]; then rm {REMOTE}/current; fi; '
           f'sudo rm -rf {REMOTE}/shared/runtime')
    print('Clean complete. VM, model cache, HTTPS certificates and local Azure state remain. Run ./deploy to install fresh.')


def ensure_ssh_key(c):
    key = Path(c['ssh_key'])
    if key.exists() and not Path(str(key) + '.pub').exists():
        raise ValueError('SSH public key is missing. Restore the matching .pub file; do not overwrite your private key.')
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        run(['ssh-keygen', '-t', 'ed25519', '-f', key])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--env-file', default=str(ROOT / '.env.deploy'), help='Local dotenv file (default: project .env.deploy)')
    p.add_argument('action', choices=['auto', 'provision', 'deploy', 'configure', 'reindex', 'clean', 'logs', 'status', 'restart', 'stop', 'vm-stop', 'vm-start'])
    p.add_argument('services', nargs='*')
    p.add_argument('--yes', action='store_true', help='Confirm destructive cleanup for the clean action')
    args = p.parse_args()
    if args.action == 'clean' and not args.yes:
        p.error('clean deletes accounts, databases and active media; use ./deploy clean --yes')
    if args.yes and args.action != 'clean':
        p.error('--yes is supported only for clean')
    source = published_release() if args.action in ['auto', 'deploy'] else None
    c = load_config(args.env_file)
    credentials = deployment_credentials(args.env_file) if args.action in ['auto', 'deploy', 'configure'] else None
    if args.action == 'auto':
        try:
            run(['az', 'account', 'show', '--output', 'none'], capture=True)
        except subprocess.CalledProcessError:
            run(['az', 'login', '--output', 'none'])
    # Resolve name/GUID consistently, without switching the user's default subscription.
    c['subscription'] = az('account', 'show', '--subscription', c['subscription'])['id']
    if args.services and args.action not in ['restart', 'logs']:
        p.error('Service names are supported only for restart and logs')
    allowed = {'edge', 'frontend', 'backend', 'postgres', 'keycloak', 'ml-api', 'ml-worker', 'gemma-embed', 'prometheus'}
    if set(args.services) - allowed:
        p.error('Unknown service name')
    if args.action == 'auto':
        ensure_ssh_key(c)
        existing = state(c) if STATE.exists() else None
        found = refresh_connection(existing) if existing is not None else False
        if not found or not existing.get('provisioned'):
            provision(c)
        s = state(c)
        print('Google OAuth redirect URI: ' + f'https://{s["domain"]}/auth/realms/mediamesh/broker/google/endpoint')
        apply_vm_size(s, c)
        ensure_ssh_network(s)
        wait_for_ssh(s)
        deploy(s, credentials, source)
        return
    if args.action == 'provision':
        ensure_ssh_key(c)
        provision(c)
        return
    s = state(c)
    if args.action not in ['vm-stop', 'vm-start'] and not refresh_connection(s):
        if args.action in ['stop', 'clean', 'status', 'logs']:
            print('The configured VM does not exist. No remote services were changed; Blob Storage was not erased. Run ./deploy to resume provisioning.')
            return
        raise ValueError('The configured VM does not exist. Run ./deploy to recreate it and resume setup.')
    if args.action == 'deploy':
        apply_vm_size(s, c)
        ensure_ssh_network(s)
        wait_for_ssh(s)
        deploy(s, credentials, source)
    elif args.action == 'reindex':
        ssh(s, f'cd {REMOTE}/current && '
               'sudo ./infra/deploy/compose.sh exec -T ml-worker python -m mediamesh_ml.reindex && '
               'sudo ./infra/deploy/compose.sh exec -T ml-worker python -m mediamesh_ml.captions backfill')
    elif args.action == 'clean':
        clean(s, confirmed=args.yes)
    elif args.action == 'configure':
        sync_runtime(s, credentials)
        ssh(s, f'cd {REMOTE}/current && sudo ./infra/deploy/compose.sh up -d --no-build --wait --wait-timeout 300')
        sync_google(s, f'{REMOTE}/current')
        print('Applied current .env.deploy settings without rebuilding images. Sign in again to refresh account access.')
    elif args.action in ['vm-stop', 'vm-start']:
        az('vm', 'deallocate' if args.action == 'vm-stop' else 'start', '--subscription', s['subscription'],
           '--resource-group', s['resource_group'], '--name', s['vm_name'])
    elif args.action == 'stop':
        ssh(s, f'if [ -f {REMOTE}/current/infra/deploy/runtime/deploy.env ]; then '
               f'cd {REMOTE}/current && sudo ./infra/deploy/compose.sh stop; '
               'else echo "No active deployment to stop."; fi')
    else:
        command = {'status': 'ps --all', 'stop': 'stop', 'restart': 'restart', 'logs': 'logs --tail=100'}[args.action]
        ssh(s, f'cd {REMOTE}/current && sudo ./infra/deploy/compose.sh {command} ' + shlex.join(args.services))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        # Never echo subprocess command arguments: they may carry configuration.
        print(f'Failed: {exc}' if not isinstance(exc, subprocess.CalledProcessError)
              else f'Command failed (exit {exc.returncode}). See the tool error above; fix it and rerun.', file=sys.stderr)
        sys.exit(1)
