import json
import re
import ssl
import uuid
from pathlib import Path


class DirectoryUnavailable(RuntimeError):
    pass


def load_config(path):
    with Path(path).open(encoding="utf-8") as source:
        config = json.load(source)
    if not isinstance(config, dict):
        raise ValueError("Directory configuration must be an object")
    for key in ("host", "domain", "baseDn", "adminGroupDn", "viewerGroupDn", "caFile"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            raise ValueError(f"Directory configuration requires {key}")
    for key in ("host", "domain"):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", config[key]):
            raise ValueError(f"Invalid directory {key}")
    if config["adminGroupDn"].casefold() == config["viewerGroupDn"].casefold():
        raise ValueError("Administrator and viewer groups must differ")
    if not Path(config["caFile"]).is_absolute() or not Path(config["caFile"]).is_file():
        raise ValueError("caFile must be an absolute path to the directory CA certificate")
    return config


class ActiveDirectoryAuth:
    def __init__(self, path):
        self.config = load_config(path)
        import ldap3
        self.ldap = ldap3
        self.tls = ldap3.Tls(
            validate=ssl.CERT_REQUIRED,
            version=ssl.PROTOCOL_TLS_CLIENT,
            ca_certs_file=self.config["caFile"],
            valid_names=[self.config["host"]],
        )

    def authenticate(self, username, password):
        from ldap3.utils.conv import escape_filter_chars

        if not isinstance(username, str) or not isinstance(password, str):
            return None
        if not password or len(password) > 1024:
            return None
        account = username.strip()
        if "@" in account:
            name, domain = account.rsplit("@", 1)
            if domain.casefold() != self.config["domain"].casefold():
                return None
        else:
            name = account
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", name):
            return None
        upn = f"{name}@{self.config['domain']}".lower()
        server = self.ldap.Server(
            self.config["host"], port=636, use_ssl=True,
            tls=self.tls, connect_timeout=5,
        )
        connection = self.ldap.Connection(
            server, user=upn, password=password,
            authentication=self.ldap.SIMPLE, receive_timeout=10,
            auto_referrals=False,
        )
        try:
            if not connection.bind():
                if connection.result.get("result") == 49:
                    return None
                raise DirectoryUnavailable("Directory bind failed")
            for role, group in (
                ("admin", self.config["adminGroupDn"]),
                ("viewer", self.config["viewerGroupDn"]),
            ):
                query = (
                    "(&(objectCategory=person)(objectClass=user)"
                    f"(userPrincipalName={escape_filter_chars(upn)})"
                    "(!(userAccountControl:1.2.840.113556.1.4.803:=2))"
                    f"(memberOf:1.2.840.113556.1.4.1941:={escape_filter_chars(group)}))"
                )
                connection.search(
                    self.config["baseDn"], query,
                    search_scope=self.ldap.SUBTREE,
                    attributes=["userPrincipalName", "objectGUID"], size_limit=2,
                )
                if connection.result.get("result") != 0:
                    raise DirectoryUnavailable("Directory group lookup failed")
                if len(connection.entries) == 1:
                    entry = connection.entries[0]
                    raw_guid = entry["objectGUID"].raw_values
                    if len(raw_guid) != 1 or len(raw_guid[0]) != 16:
                        raise DirectoryUnavailable("Directory returned an invalid objectGUID")
                    identity = uuid.UUID(bytes_le=raw_guid[0])
                    return {
                        "username": f"ad:{identity}", "displayName": upn, "role": role,
                    }
            return None
        except self.ldap.core.exceptions.LDAPException as error:
            raise DirectoryUnavailable("Directory connection or lookup failed") from error
        finally:
            connection.unbind()
