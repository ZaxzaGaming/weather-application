"""Write optional Active Directory configuration; no passwords are stored."""

import argparse
import json
from pathlib import Path

from directory_auth import load_config
from app_paths import DATA_DIR


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="Domain controller certificate DNS name")
    parser.add_argument("--domain", required=True, help="User principal name suffix")
    parser.add_argument("--base-dn", required=True)
    parser.add_argument("--admin-group-dn", required=True)
    parser.add_argument("--viewer-group-dn", required=True)
    parser.add_argument("--ca-file", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=DATA_DIR / "directory_auth.json")
    args = parser.parse_args()
    config = {
        "host": args.host, "domain": args.domain, "baseDn": args.base_dn,
        "adminGroupDn": args.admin_group_dn, "viewerGroupDn": args.viewer_group_dn,
        "caFile": str(args.ca_file.resolve(strict=True)),
    }
    # Validate before creating the final configuration; never replace an existing setup.
    import tempfile
    with tempfile.TemporaryDirectory() as temporary:
        candidate = Path(temporary) / "directory_auth.json"
        candidate.write_text(json.dumps(config), encoding="utf-8")
        load_config(candidate)
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(config, target, indent=2)
        target.write("\n")
    print("LDAPS configuration created. Restart the app to enable directory sign-in.")


if __name__ == "__main__":
    main()
