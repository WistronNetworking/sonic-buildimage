#!/bin/bash
resolvconf_updates=true
ZTP_DHCP_POLICY_FILE=/etc/network/ifupdown2/policy.d/ztp_dhcp.json
ZTP_CLEANUP_PORTS=()

function wait_networking_service_done() {
    local -i _WDOG_CNT="1"
    local -ir _WDOG_MAX="30"

    local -r _TIMEOUT="1s"

    while [[ "${_WDOG_CNT}" -le "${_WDOG_MAX}" ]]; do
        networking_status="$(systemctl is-active networking 2>&1)"

        if [[ "${networking_status}" == active || "${networking_status}" == inactive || "${networking_status}" == failed ]] ; then
            return
        fi

        echo "interfaces-config: networking service is running, wait for it done"

        let "_WDOG_CNT++"
        sleep "${_TIMEOUT}"
    done

    echo "interfaces-config: networking service is still running after 30 seconds, killing it"
    systemctl kill networking 2>&1
}

function resolvconf_updates_disable() {
    resolvconf --updates-are-enabled
    if [[ $? -ne 0 ]]; then
        resolvconf_updates=false
    fi
    resolvconf --disable-updates
}

function resolvconf_updates_restore() {
    if [[ $resolvconf_updates == true ]]; then
        resolvconf --enable-updates
    fi
}

# Snapshot only operational front-panel ports during ZTP teardown. The ZTP
# profile is removed before this service is restarted, while its DHCP policy
# remains present until this service returns.
function snapshot_ztp_cleanup_ports() {
    local oper_status
    local port_key

    [[ -e "${ZTP_DHCP_POLICY_FILE}" ]] || return 0
    [[ "$(sonic-db-cli CONFIG_DB HGET "ZTP|mode" "profile")" != "active" ]] || return 0

    while IFS= read -r port_key; do
        [[ -n "${port_key}" ]] || continue

        oper_status=$(sonic-db-cli APPL_DB HGET "${port_key}" "oper_status")
        if [[ "${oper_status}" == "up" ]]; then
            ZTP_CLEANUP_PORTS+=("${port_key#PORT_TABLE:}")
        fi
    done < <(sonic-db-cli APPL_DB KEYS "PORT_TABLE:Ethernet*")
}

# networking removes the old ZTP Ethernet stanzas with ifdown, which clears
# IFF_UP on their SAI host interfaces. Restore only candidates which remain
# administratively enabled in the post-ZTP CONFIG_DB.
function restore_ztp_cleanup_ports() {
    local admin_status
    local failed=false
    local missing
    local port
    local port_key
    local retry

    [[ "${#ZTP_CLEANUP_PORTS[@]}" -gt 0 ]] || return 0

    # A config reload may recreate host interfaces asynchronously. Wait once
    # for all still-enabled candidates, rather than waiting per port.
    for ((retry = 0; retry < 30; retry++)); do
        missing=false
        for port in "${ZTP_CLEANUP_PORTS[@]}"; do
            port_key="PORT|${port}"
            admin_status=$(sonic-db-cli CONFIG_DB HGET "${port_key}" "admin_status")
            if [[ "${admin_status}" == "up" && ! -e "/sys/class/net/${port}" ]]; then
                missing=true
                break
            fi
        done

        [[ "${missing}" == false ]] && break
        sleep 1
    done

    for port in "${ZTP_CLEANUP_PORTS[@]}"; do
        port_key="PORT|${port}"
        admin_status=$(sonic-db-cli CONFIG_DB HGET "${port_key}" "admin_status")

        # Skip ports removed by breakout/config reload or explicitly shut down.
        [[ "${admin_status}" == "up" ]] || continue

        if [[ ! -e "/sys/class/net/${port}" ]]; then
            echo "interfaces-config: ZTP cleanup could not find host interface ${port}"
            failed=true
            continue
        fi

        if ! ip link set dev "${port}" up; then
            echo "interfaces-config: ZTP cleanup failed to restore host interface ${port}"
            failed=true
            continue
        fi

        # Do not override a concurrent admin-down or port deletion.
        if [[ "$(sonic-db-cli CONFIG_DB HGET "${port_key}" "admin_status")" != "up" ]]; then
            ip link set dev "${port}" down || true
            continue
        fi

        echo "interfaces-config: restored host interface ${port} after ZTP cleanup"
    done

    [[ "${failed}" == false ]]
}

snapshot_ztp_cleanup_ports

# Do not run DNS configuration update during the shutdowning of the management interface. 
# This operation is redundant as there will be an update after the start of the interface.
resolvconf_updates_disable

if [[ $(ifquery --running eth0) ]]; then
    wait_networking_service_done
    ifdown --force eth0
fi

# Check if ZTP DHCP policy has been installed
if [[ -e "${ZTP_DHCP_POLICY_FILE}" ]]; then
    # Obtain port operational state information
    redis-dump -d 0 -k "PORT_TABLE:Ethernet*"  -y > /tmp/ztp_port_data.json

    if [[ $? -ne 0 || ! -e /tmp/ztp_port_data.json || "$(cat /tmp/ztp_port_data.json)" = "" ]]; then
        echo "{}" > /tmp/ztp_port_data.json
    fi

    # Create an input file with ztp input information
    echo "{ \"PORT_DATA\" : $(cat /tmp/ztp_port_data.json) }" > \
          /tmp/ztp_input.json
else
    echo "{ \"ZTP_DHCP_DISABLED\" : \"true\" }" > /tmp/ztp_input.json
fi

# Create /e/n/i file for existing and active interfaces, dhcp6 sytcl.conf and dhclient.conf
CFGGEN_PARAMS=" \
    -d -j /tmp/ztp_input.json \
    -t /usr/share/sonic/templates/interfaces.j2,/etc/network/interfaces \
    -t /usr/share/sonic/templates/90-dhcp6-systcl.conf.j2,/etc/sysctl.d/90-dhcp6-systcl.conf \
    -t /usr/share/sonic/templates/dhclient.conf.j2,/etc/dhcp/dhclient.conf \
"
sonic-cfggen $CFGGEN_PARAMS

[[ -f /var/run/dhclient.eth0.pid ]] && kill `cat /var/run/dhclient.eth0.pid` && rm -f /var/run/dhclient.eth0.pid
[[ -f /var/run/dhclient6.eth0.pid ]] && kill `cat /var/run/dhclient6.eth0.pid` && rm -f /var/run/dhclient6.eth0.pid

for intf_pid in $(ls -1 /var/run/dhclient*.Ethernet*.pid 2> /dev/null); do
    [[ -f ${intf_pid} ]] && kill `cat ${intf_pid}` && rm -f ${intf_pid}
done

/usr/bin/resolv-config.sh cleanup
# Restore DNS configuration update to the previous state.
resolvconf_updates_restore

# Read sysctl conf files again
sysctl -p /etc/sysctl.d/90-dhcp6-systcl.conf

systemctl restart networking

if ! restore_ztp_cleanup_ports; then
    echo "interfaces-config: one or more ZTP front-panel host interfaces were not restored"
fi

# Clean-up created files
rm -f /tmp/ztp_input.json /tmp/ztp_port_data.json
