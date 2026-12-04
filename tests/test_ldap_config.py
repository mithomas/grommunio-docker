#!/usr/bin/env python3
"""
Verification Test: Admin API LDAP Configuration & Database Persistence
1. GET /system/mconf/ldap returns the default group mappings and LDAP enabled.
2. A PUT (as the Admin UI save does) succeeds without permission errors, is returned by the next GET,
   and is persisted in the MariaDB default_orgparam table.
3. The original configuration is restored and the restore is verified in the database.
"""
import copy
import sys

from env_helper import admin_session, api, container_exec, wait_until

PUT_PATH = "/system/mconf/ldap?force=true"


def db_value(key):
    """Reads the persisted LDAP setting from the MariaDB default_orgparam table."""
    query = (
        "import os, sys; os.chdir('/usr/share/grommunio-admin-api'); "
        "sys.path.insert(0, '/usr/share/grommunio-admin-api'); "
        "from orm.domains import DefaultOrgParam; "
        f"row = DefaultOrgParam.query.filter_by(key={key!r}).first(); "
        "print(row.value if row else '')"
    )
    res = container_exec("python3", "-c", query)
    return res.stdout.strip() if res.returncode == 0 and res.stdout.strip() else None


def _get_display_name(session):
    """Fetches /system/mconf/ldap and returns (http_status, users.displayName)."""
    status, resp = api("GET", "/system/mconf/ldap", session=session)
    return status, (resp or {}).get("data", {}).get("users", {}).get("displayName")


def check_ldap_config():
    print("==> Checking Admin API LDAP configuration & database persistence...")
    try:
        session = admin_session()
    except RuntimeError as ex:
        print(f"    [-] {ex}", file=sys.stderr)
        return False
    if not session.csrf:
        print("    [-] Missing CSRF token from login response.", file=sys.stderr)
        return False

    status, body = api("GET", "/system/mconf/ldap", session=session)
    if status != 200 or not body:
        print(f"    [-] GET /system/mconf/ldap returned HTTP {status}", file=sys.stderr)
        return False
    original = body["data"]

    missing = [k for k in ("groupMemberAttr", "groupaddr", "groupfilter", "groupname") if not original.get("groups", {}).get(k)]
    if missing:
        print(f"    [-] Missing default group configurations: {missing}", file=sys.stderr)
        return False
    if original.get("disabled") is True:
        print("    [-] LDAP is unexpectedly reported as disabled.", file=sys.stderr)
        return False
    print("    [+] Default LDAP groups are configured and LDAP is enabled.")

    old_value = original["users"]["displayName"]
    new_value = "cn" if old_value != "cn" else "displayName"
    modified = copy.deepcopy(original)
    modified["users"]["displayName"] = new_value

    ok = False
    try:
        status, body = api("PUT", PUT_PATH, body=modified, session=session)
        if status != 200:
            print(f"    [-] PUT /system/mconf/ldap failed with HTTP {status}: {body}", file=sys.stderr)
            return False

        last = {}

        def got_new_value():
            st, val = _get_display_name(session)
            last["status"] = st
            last["value"] = val
            return st == 200 and val == new_value

        if not wait_until(got_new_value, 5):
            print(
                f"    [-] Changed value was not returned by the next GET "
                f"(status={last.get('status')}, got={last.get('value')!r}, expected={new_value!r}).",
                file=sys.stderr,
            )
            return False

        for i in range(5):
            st, val = _get_display_name(session)
            if st != 200 or val != new_value:
                print(
                    f"    [-] Inconsistent GET #{i + 1} after update "
                    f"(status={st}, got={val!r}, expected={new_value!r}).",
                    file=sys.stderr,
                )
                return False

        if db_value("ldap_user_displayname") != new_value:
            print(f"    [-] default_orgparam does not contain the saved value '{new_value}'.", file=sys.stderr)
            return False
        print(f"    [+] Change persisted via API and in database ({old_value} -> {new_value}).")
        ok = True
    finally:
        status, _ = api("PUT", PUT_PATH, body=original, session=session)
        restored_api = wait_until(lambda: _get_display_name(session) == (200, old_value), 5)
        restored = status == 200 and restored_api and db_value("ldap_user_displayname") == old_value
        if restored:
            print("    [+] Original configuration restored.")
        else:
            print("    [-] Failed to restore the original LDAP configuration.", file=sys.stderr)
            ok = False
    return ok


def main():
    if check_ldap_config():
        print("[+] LDAP CONFIGURATION TEST PASSED!\n")
        return 0
    print("[-] LDAP CONFIGURATION TEST FAILED.\n", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
