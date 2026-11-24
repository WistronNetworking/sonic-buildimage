#!/bin/bash

# PSU1 is 3-0059 and PSU2 is 3-0058. The pmbus hwmon index is dynamic,
# and the hwmon node can appear a few seconds after the platform init
# script creates the device. Wait for every present PSU before scanning.
PSU_DEVS=(3-0059 3-0058)
CPLD_PATH="/sys/bus/i2c/devices/0-0033"
PSU_HWMON_WAIT_LOOPS=50  # 50 x 0.2s = 10s

psu_hwmon_ready() {
    local idx
    for idx in "${!PSU_DEVS[@]}"; do
        if [ "$(cat "$CPLD_PATH/psu$((idx + 1))_present" 2>/dev/null)" != "1" ]; then
            continue
        fi
        if ! compgen -G "/sys/bus/i2c/devices/${PSU_DEVS[$idx]}/hwmon/hwmon*/in1_input" >/dev/null; then
            return 1
        fi
    done
    return 0
}

for ((i = 0; i < PSU_HWMON_WAIT_LOOPS; i++)); do
    psu_hwmon_ready && break
    sleep 0.2
done

directories=()
for dev in "${PSU_DEVS[@]}"; do
    for d in /sys/bus/i2c/devices/$dev/hwmon/hwmon*; do
        if [ -d "$d" ]; then
            directories+=("$d")
        fi
    done
done

# PSU corresponding parameters
VOLTAGE_110V_MIN=90
VOLTAGE_110V_MIN_MW=90000
VOLTAGE_110V_MAX=132
VOLTAGE_220V_MIN=180
VOLTAGE_220V_MAX=264
VOLTAGE_110_1_VALUE=810  # 110V for one bank
VOLTAGE_110_2_VALUE=1810  # 110V for two banks
VOLTAGE_220_1_VALUE=1410  # 220V for one bank
VOLTAGE_220_2_VALUE=2400  # 220V for two banks

# Initialize variables for minimum value and its corresponding parameter
min_value=""
min_param=""

# List of parameters to extract
parameters=("in1_input")

# Read and find the minimum parameter value from each directory
for directory in "${directories[@]}"; do
    # echo "directory $directory"
    for param in "${parameters[@]}"; do
	# echo "param $param"
        file_path="$directory/$param"
        if [ -e "$file_path" ]; then
            value=$(<"$file_path")

            # Skip iteration if value is less than 110V requirement
            if [ "$value" -lt "$VOLTAGE_110V_MIN_MW" ]; then
                continue
            fi

            # echo "Found value: $value for parameter: $param in directory: $directory"
            if [ -z "$min_value" ] || [ "$value" -lt "$min_value" ]; then
                # echo "Updating minimum value to: $value for parameter: $param"
                min_value="$value"
                min_param="$param"
            fi
        fi
    done
done


# Decide the boardID
# 3 : EVT
# 1 : DVT
BOARD_ID_EVT=3
BOARD_ID_DVT=1

xboard_id="$BOARD_ID_EVT"
file_path="/sys/bus/i2c/devices/0-0033/board_id"

# Check if the file exists
if [ -f "$file_path" ]; then
    # Read the content of the file and assign it to xboard_id
    xboard_id=$(cat "$file_path")
fi
# echo "xboard_id: $xboard_id"

# Define the variables for 110V/220V
#PSU_VSENSE_110V=0
#PSU_VSENSE_220V=1

#value_watts=$(awk "BEGIN {print $min_value / 1000}")
if [ -n "$min_value" ]; then
    value_watts=$(printf "%.0f" "$(awk -v v="$min_value" 'BEGIN {print v / 1000}')")
else
    value_watts=0
fi
vsense_file_path="/sys/bus/i2c/devices/0-0033/psu_vsense"

poetool mgmt set_power_banks 1 250 585 480 0xa
poetool mgmt set_power_banks 2 400 585 480 0xa

#
#if [ "$value_watts" -ge "$VOLTAGE_220V_MIN" ] && [ "$value_watts" -le "$VOLTAGE_220V_MAX" ]; then
    # echo "220V"
#    if [ "$xboard_id" -eq "$BOARD_ID_EVT" ]; then
        # echo "EVT"
        # For 110v PSUx2
#        poetool mgmt set_power_banks 3 2400 570 440 0xa
        # For 110v PSUx1
#        poetool mgmt set_power_banks 1 1410 570 440 0xa
#        poetool mgmt set_power_banks 2 1410 570 440 0xa
#    else
#        value_to_write=$PSU_VSENSE_220V
#        echo "$value_to_write" > "$vsense_file_path"
        # echo "Value written to $vsense_file_path: $value_to_write"
#    fi
#else
#    # echo "110V"
#    if [ "$xboard_id" -eq "$BOARD_ID_EVT" ]; then
        # echo "EVT"
         # For 110v PSUx2
#        poetool mgmt set_power_banks 3 1810 570 440 0xa
        # For 110v PSUx1
#        poetool mgmt set_power_banks 1 810 570 440 0xa
#        poetool mgmt set_power_banks 2 810 570 440 0xa
#    else
#        value_to_write=$PSU_VSENSE_110V
#        echo "$value_to_write" > "$vsense_file_path"
        # echo "Value written to $vsense_file_path: $value_to_write"
#    fi

#fi
