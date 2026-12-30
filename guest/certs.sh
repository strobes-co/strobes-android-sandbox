#!/system/bin/sh
# Certificates the person or the bridge's proxy adds count as the system's own,
# or most apps would refuse the proxy: since Android 7 they ignore user ones.
# Android reads them from an APEX that can't be written to, so a copy with ours
# added is mounted over it, for each process that has a view of its own.

added=/data/misc/user/0/cacerts-added
apex=/apex/com.android.conscrypt/cacerts
old=/system/etc/security/cacerts
copy=/data/adb/strobes/cacerts

listing() { ls -l $added 2>/dev/null | md5sum; }

covered() { nsenter -t "$1" -m -- /system/bin/sh -c "[ -e $apex/.strobes ]" 2>/dev/null; }

cover() {
    nsenter -t "$1" -m -- /system/bin/sh -c "mount --bind $copy $apex; mount --bind $copy $old" 2>/dev/null
}

# Contents are replaced in place, so what is mounted already changes with them.
fill() {
    mkdir -p $copy
    if [ ! -e $copy/.strobes ]; then
        cp $apex/* $copy/
        ls $copy > $copy/.strobes
    fi
    for f in $(ls $copy); do
        grep -qxF "$f" $copy/.strobes || rm -f "$copy/$f"
    done
    cp $added/* $copy/ 2>/dev/null
    chown -R 0:0 $copy
    chmod 755 $copy
    chmod 644 $copy/* $copy/.strobes
    chcon -R u:object_r:system_security_cacerts_file:s0 $copy
}

fill
seen=$(listing)
while :; do
    # Zygote's view is what each new app starts from.
    for pid in 1 $(pidof zygote64 zygote webview_zygote); do
        covered "$pid" || cover "$pid"
    done
    now=$(listing)
    if [ "$now" != "$seen" ]; then
        fill
        seen=$now
    fi
    sleep 3
done
