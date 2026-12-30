#!/system/bin/sh
# Turns a fresh LineageOS into a device ready for security testing: root, the
# Strobes Bridge, ADB for this computer's key only, no setup screens.
#
# The host gives two small disks, told apart by their serial number:
#   strobes-files  a tar with the apps and scripts, the same for everyone
#   strobes-key    the ADB public keys to allow, one per line

here=${0%/*}
home=/data/adb/strobes
export PATH=$here:$PATH

disk() {
    for b in /sys/block/vd*; do
        [ "$(cat "$b/serial" 2>/dev/null)" = "$1" ] && echo "/dev/block/${b##*/}" && return
    done
}

# ---- before Android starts ----

unpack() {
    local files; files=$(disk strobes-files)
    [ -n "$files" ] || return
    local version; version=$(tar xOf "$files" version 2>/dev/null)
    [ "$version" = "$(cat $home/version 2>/dev/null)" ] && return
    rm -rf $home
    mkdir -p $home
    tar xf "$files" -C $home || return
    chown -R 0:0 $home
    chmod -R 700 $home
}

# What Magisk's own app does in its "additional setup".
magisk_files() {
    local to=/data/adb/magisk apk=$home/magisk.apk
    [ -x $to/busybox ] && return
    local abi; abi=$(getprop ro.product.cpu.abi)
    rm -rf $home/tmp $to
    mkdir -p $home/tmp $to
    unzip -oq $apk 'assets/*' "lib/$abi/*" -d $home/tmp || return
    for lib in $home/tmp/lib/$abi/lib*.so; do
        local name=${lib##*/lib}
        cp "$lib" "$to/${name%.so}"
    done
    cp $home/tmp/assets/*.sh $to/
    chown -R 0:0 $to
    chmod -R 755 $to
    rm -rf $home/tmp
}

adb_keys() {
    local from keys=/data/misc/adb/adb_keys; from=$(disk strobes-key)
    [ -n "$from" ] || return
    mkdir -p /data/misc/adb
    { tr -d '\000' < "$from"; echo; } > $keys
    chown 1000:2000 /data/misc/adb $keys
    chmod 2750 /data/misc/adb
    chmod 640 $keys
    restorecon -R /data/misc/adb
}

# Intel and AMD computers: a translator for apps that only come for ARM.
arm_translator() {
    [ -d $home/arm ] || return
    local to=/data/adb/modules/strobes_arm
    [ "$(cat $home/version)" = "$(cat $to/from 2>/dev/null)" ] && return
    rm -rf $to
    mkdir -p /data/adb/modules
    cp -r $home/arm $to
    chown -R 0:0 $to
    find $to -type d -exec chmod 755 {} +
    find $to -type f -exec chmod 644 {} +
    chmod 755 $to/system/bin/* $to/system/bin/arm64/*
    chcon -R u:object_r:system_file:s0 $to/system
    chcon -R u:object_r:system_lib_file:s0 $to/system/lib64
    cp $home/version $to/from
}

# ---- once Android is up ----

root_for() {
    magisk --sqlite "REPLACE INTO policies (uid,policy,until,logging,notification) VALUES($1,2,0,1,0)" >/dev/null
}

prepare_once() {
    [ -e $home/prepared ] && return
    settings put global device_provisioned 1
    settings put secure user_setup_complete 1
    pm disable-user --user 0 org.lineageos.setupwizard >/dev/null 2>&1
    # A phone's size: 360 by 640, on 720 by 1280.
    wm density 320
    settings put global development_settings_enabled 1
    # Nothing here is worth a lock, a sleep or a report to anyone.
    locksettings set-disabled true >/dev/null 2>&1
    settings put global stay_on_while_plugged_in 15
    settings put system screen_off_timeout 2147483647
    settings put secure stats_collection 0
    settings put global verifier_verify_adb_installs 0
    settings put global package_verifier_enable 0
    settings put secure immersive_mode_confirmations confirmed
    settings put global heads_up_notifications_enabled 0
    for apk in magisk bridge; do
        cp $home/$apk.apk /data/local/tmp/$apk.apk
        chmod 644 /data/local/tmp/$apk.apk
        pm install -r -g /data/local/tmp/$apk.apk >/dev/null
        rm /data/local/tmp/$apk.apk
    done
    dumpsys deviceidle whitelist +co.strobes.bridge >/dev/null
    root_for 2000
    root_for "$(pm list packages -U co.strobes.bridge | sed 's/.*uid://')"
    input keyevent HOME
    touch $home/prepared
}

arm_programs() {
    [ -d /data/adb/modules/strobes_arm ] || return
    [ -e /proc/sys/fs/binfmt_misc/register ] || mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc
    for f in arm64_exe arm64_dyn; do
        [ -e /proc/sys/fs/binfmt_misc/$f ] || cat /system/etc/binfmt_misc/$f > /proc/sys/fs/binfmt_misc/register
    done
}

# The bridge sets a proxy that ends with it. After being cut off, Android still
# checks its connection through it, and never lets apps online. It only gets out
# of that by starting again without the proxy.
online() {
    local n=0
    while [ $n -lt 15 ]; do
        ip rule | grep -q 'uidrange 0-2147483647' && return
        n=$((n + 1))
        sleep 1
    done
    [ -n "$(settings get global global_http_proxy_host | grep -v null)" ] || return
    settings put global http_proxy :0
    for s in host port exclusion_list; do settings delete global global_http_proxy_$s; done
    sync
    reboot
    sleep 60
}

case $1 in
    early)
        unpack
        magisk_files
        arm_translator
        ;;
    late)
        # Android drops keys it hasn't seen connect for a week.
        settings put global adb_allowed_connection_time 0
        adb_keys
        settings put global adb_enabled 1
        # It may have read its keys before these were there.
        setprop ctl.restart adbd
        prepare_once
        arm_programs 2>/dev/null
        online >/dev/null
        # What the host waits for.
        resetprop strobes.ready 1
        exec sh $home/certs.sh
        ;;
esac
