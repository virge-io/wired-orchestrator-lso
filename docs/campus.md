# Campus switches

Two products: `switch Juniper` and `corelink` (an LACP trunk between two switches, 1 to 8 members). NetBox is the source of truth; LSO configures the switches. Products, fields and workflows have the same names as in `wired-orchestrator-cnaas`.

| Workflow | What it does |
|---|---|
| `task_bootstrap_campus` | Fills NetBox with device types, roles, site, prefixes, VLANs and the config context `campus-base-system`. Run it first |
| `create_switch` | Plans a switch and reserves its management address. The subscription stays in `PROVISIONING` |
| `ztp_switch` | Takes a pre-staged switch into management: checks the serial number, configures it, makes the subscription `ACTIVE` |
| `modify_switch_sync` | Pushes the configuration again, for example after a change in NetBox |
| `validate_switch`, `validate_corelink` | Compare NetBox, the configuration on the switch, and the LLDP neighbours |
| `create_corelink`, `modify_corelink`, `terminate_corelink` | Configure the ends that are under management. An end that is still planned gets the corelink from `ztp_switch` |
| `terminate_switch` | Decommissions the switch in NetBox. **The switch keeps its configuration**, because without it nobody can log in |

With `LSO_ENABLED=False` the same workflows run with only NetBox.

## Before `ztp_switch`: pre-stage the switch

There is no zero touch provisioning yet. Configure by hand:

- a root password, and a user with an SSH key for LSO (class `super-user`)
- `system services netconf ssh`
- the management address that `create_switch` reserved, on `irb.<management VLAN>`, and a way to reach it

Remove the factory configuration of ports that become corelink members. Junos refuses a port that is in a LAG and also has a `unit 0`.

## Set up LSO

1. Put the private key in `docker/overrides/lso/`. Git ignores that directory, and the container sees it as `/app/overrides`.
2. Create `docker/overrides/lso/lso.env`:

   ```bash
   ANSIBLE_NET_USERNAME=wfo
   ANSIBLE_NET_SSH_KEYFILE=/app/overrides/id_ed25519
   LSO_REPORT_TOKEN=<random value>
   ```

3. Put the same `LSO_REPORT_TOKEN` in `docker/overrides/orchestrator/orchestrator.env`.
4. Start with `COMPOSE_PROFILES=lso LSO_ENABLED=True docker compose up`.

The playbooks do not check the SSH host key of a switch. The check of the serial number in `ztp_switch` is not a replacement for that.

## Site settings

The config context `campus-base-system` in NetBox holds what all switches share, under the key `campus_base_system`:

| Key | Value |
|---|---|
| `domain_name`, `login_message` | text |
| `dns_servers`, `ntp_servers`, `syslog_servers` | list of `{"host": ..., "port": ...}`; only syslog uses the port |
| `users` | list of `{"username", "class", "password_hash", "ssh_key"}`. A password that is not a hash is refused |
| `core_next_hop` | default route of the core switches. Set it when LSO or an administrator is outside the management VLAN |

## The NMS pages

The UI (`wired-orchestrator-ui-lso`) shows all switches under `/nms`. Live data of a switch is only read when somebody asks for it, and the page shows how old it is.

## How a change reaches a switch

```mermaid
sequenceDiagram
    WFO->>LSO: campus_config.yaml, commit=false
    LSO->>WFO: difference with the switch
    Note over WFO: engineer confirms, only if there is a difference
    WFO->>LSO: campus_config.yaml, commit=true
    LSO->>Switch: commit confirmed 5
    LSO->>Switch: does it still answer?
    LSO->>Switch: confirm the commit
    LSO->>WFO: done
```

- **Configuration groups.** Everything is in the groups `wfo-base` and `wfo-corelink-aeN`. Settings outside the groups stay as they are and win over the groups. The dry run therefore does not see a manual setting that overrides a group.
- **A switch that does not answer** after the commit restores its old configuration after five minutes, and the workflow fails. Retry after that time.
- **What was confirmed is what is committed.** If NetBox changed in between, the commit stops. Abort and start again.
- **Order.** A new corelink goes to the far end first, because the core end cuts the old path.
- **Loops.** Every corelink turns RSTP on for its LAG. The first core switch is the root, the next one is the backup. Ports without a corelink keep the RSTP setting they already had.
- **Last corelink.** `terminate_corelink` leaves the configuration on a switch that has no other corelink, because removing it cuts that switch off.

| Where | What |
|---|---|
| `services/campus_config.py` | Reads the wanted configuration from NetBox and makes the Ansible inventory |
| `ansible/plays_and_roles/campus/` | Templates that turn it into Junos |
| `workflows/campus_lso.py` | The steps: facts, dry run, confirm, commit |
| `services/lso_reports.py` | Endpoint where the playbooks post results. LSO itself only returns the text output of Ansible |
| `services/nms_api.py`, `services/lso_live.py` | The API of the `/nms` pages in the UI, and what LSO last read from a switch |
| `tests/unit/junos/` | The complete expected configuration, for review |
