import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from pathlib import Path
from user_profiles import UserProfiles


USERNAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{2,31}$")
STATION_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 1024
PBKDF2_ITERATIONS = 600_000
SESSION_LIFETIME_SECONDS = 8 * 60 * 60
_UNSET = object()


class AccessControl:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._sessions = {}
        self._failed_logins = {}
        self._users = self._read_users()
        self.profiles = UserProfiles(self.path.with_name("user_profiles.json"))

    def _read_users(self):
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as source:
                payload = json.load(source)
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"User database is unreadable: {error}") from error
        users = payload.get("users") if isinstance(payload, dict) else None
        if not isinstance(users, list):
            raise ValueError("User database must contain a users array")
        result = {}
        for user in users:
            if not isinstance(user, dict):
                raise ValueError("User database contains an invalid entry")
            username = self._normalize_username(user.get("username", ""))
            if user.get("role") not in {"admin", "viewer"}:
                raise ValueError("User database contains an invalid role")
            if not isinstance(user.get("salt"), str) or not isinstance(user.get("passwordHash"), str):
                raise ValueError("User database contains invalid password data")
            allowed_station_ids = self._normalize_station_ids(
                user.get("allowedStationIds")
            )
            result[username] = {
                "username": username,
                "role": user["role"],
                "enabled": bool(user.get("enabled", True)),
                "allowedStationIds": allowed_station_ids,
                "salt": user["salt"],
                "passwordHash": user["passwordHash"],
            }
        return result

    @staticmethod
    def _normalize_station_ids(station_ids):
        if station_ids is None:
            return None
        if not isinstance(station_ids, list):
            raise ValueError("allowedStationIds must be an array or null")
        if any(
            not isinstance(station_id, str)
            or not STATION_ID_PATTERN.fullmatch(station_id)
            for station_id in station_ids
        ):
            raise ValueError("allowedStationIds contains an invalid location ID")
        return sorted(set(station_ids))

    @staticmethod
    def _normalize_username(username):
        username = str(username or "").strip()
        if not USERNAME_PATTERN.fullmatch(username):
            raise ValueError("Username must be 3-32 letters, numbers, dots, underscores, or hyphens")
        return username.lower()

    @staticmethod
    def _validate_password(password):
        if not isinstance(password, str) or not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
            raise ValueError("Password must be between 12 and 1024 characters")

    @staticmethod
    def _password_hash(password, salt):
        return hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            PBKDF2_ITERATIONS,
        ).hex()

    def _write_users(self):
        fd, temporary_path = tempfile.mkstemp(
            prefix=".users-",
            suffix=".json",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump({"users": list(self._users.values())}, target, indent=2)
                target.write("\n")
            os.replace(temporary_path, self.path)
        finally:
            if os.path.exists(temporary_path):
                os.remove(temporary_path)

    def has_users(self):
        with self._lock:
            return bool(self._users)

    def create_initial_admin(self, username, password):
        normalized = self._normalize_username(username)
        self._validate_password(password)
        with self._lock:
            if self._users:
                raise ValueError("Initial administrator has already been created")
            self._users[normalized] = self._new_user(normalized, password, "admin")
            self._write_users()
            return self._public_user(self._users[normalized])

    def create_user(self, username, password, role="viewer", allowed_station_ids=None):
        normalized = self._normalize_username(username)
        self._validate_password(password)
        if role not in {"admin", "viewer"}:
            raise ValueError("Role must be admin or viewer")
        allowed_station_ids = self._normalize_station_ids(allowed_station_ids)
        with self._lock:
            if normalized in self._users:
                raise ValueError("A user with that username already exists")
            self._users[normalized] = self._new_user(
                normalized,
                password,
                role,
                allowed_station_ids,
            )
            self._write_users()
            return self._public_user(self._users[normalized])

    @classmethod
    def _new_user(cls, username, password, role, allowed_station_ids=None):
        salt = secrets.token_bytes(16)
        return {
            "username": username,
            "role": role,
            "enabled": True,
            "allowedStationIds": allowed_station_ids,
            "salt": salt.hex(),
            "passwordHash": cls._password_hash(password, salt),
        }

    @staticmethod
    def _public_user(user):
        public_user = {
            "username": user["username"],
            "role": user["role"],
            "enabled": user["enabled"],
            "allowedStationIds": user["allowedStationIds"],
        }
        return public_user

    def list_users(self):
        with self._lock:
            return [
                self._public_user(self._users[username])
                for username in sorted(self._users)
            ] + self.profiles.directory_users()

    def authenticate(self, username, password):
        try:
            normalized = self._normalize_username(username)
        except ValueError:
            normalized = ""
        password = password if isinstance(password, str) else ""
        if len(password) > PASSWORD_MAX_LENGTH:
            return None
        with self._lock:
            user = self._users.get(normalized)
            salt = bytes.fromhex(user["salt"]) if user else bytes(16)
            expected = user["passwordHash"] if user else self._password_hash("not-a-user", salt)
            actual = self._password_hash(password, salt)
            if not user or not user["enabled"] or not hmac.compare_digest(actual, expected):
                return None
            return self._public_user(user)

    def change_password(self, username, current_password, new_password):
        normalized = self._normalize_username(username)
        self._validate_password(new_password)
        if not isinstance(current_password, str) or len(current_password) > PASSWORD_MAX_LENGTH:
            return False

        with self._lock:
            user = self._users.get(normalized)
            if user is None or not user["enabled"]:
                return False
            salt = bytes.fromhex(user["salt"])
            supplied_hash = self._password_hash(current_password, salt)
            if not hmac.compare_digest(supplied_hash, user["passwordHash"]):
                return False
            self.update_user(normalized, password=new_password)
            return True

    def update_user(
        self,
        username,
        role=None,
        enabled=None,
        password=None,
        allowed_station_ids=_UNSET,
    ):
        if isinstance(username, str) and username.startswith("ad:"):
            if role is not None or password is not None:
                raise ValueError("Directory roles and passwords are managed in Active Directory")
            station_ids = (
                None if allowed_station_ids is _UNSET
                else self._normalize_station_ids(allowed_station_ids)
            )
            if allowed_station_ids is not _UNSET and station_ids is None:
                raise ValueError("Directory location access must be an explicit list")
            with self._lock:
                profile = self.profiles.update_directory(username, enabled, station_ids)
                return profile
        normalized = self._normalize_username(username)
        if role is not None and role not in {"admin", "viewer"}:
            raise ValueError("Role must be admin or viewer")
        if enabled is not None and not isinstance(enabled, bool):
            raise ValueError("Enabled must be a boolean")
        if password is not None:
            self._validate_password(password)
        if allowed_station_ids is not _UNSET:
            allowed_station_ids = self._normalize_station_ids(allowed_station_ids)

        with self._lock:
            user = self._users.get(normalized)
            if user is None:
                raise KeyError("User not found")
            next_role = role if role is not None else user["role"]
            next_enabled = enabled if enabled is not None else user["enabled"]
            session_revocation_required = (
                next_role != user["role"]
                or next_enabled != user["enabled"]
                or password is not None
                or (
                    allowed_station_ids is not _UNSET
                    and allowed_station_ids != user["allowedStationIds"]
                )
            )
            if user["role"] == "admin" and user["enabled"] and (next_role != "admin" or not next_enabled):
                enabled_admins = sum(
                    item["role"] == "admin" and item["enabled"]
                    for item in self._users.values()
                )
                if enabled_admins <= 1:
                    raise ValueError("At least one enabled administrator must remain")
            user["role"] = next_role
            user["enabled"] = next_enabled
            if allowed_station_ids is not _UNSET:
                user["allowedStationIds"] = allowed_station_ids
            if password is not None:
                replacement = self._new_user(
                    normalized,
                    password,
                    next_role,
                    user["allowedStationIds"],
                )
                user.update(replacement)
                user["enabled"] = next_enabled
            self._write_users()
            if session_revocation_required:
                self.revoke_user_sessions(normalized)
            return self._public_user(user)

    def create_session(self, username, directory_user=None):
        with self._lock:
            if directory_user is not None and (
                not username.startswith("ad:")
                or directory_user.get("username") != username
                or directory_user.get("role") not in {"admin", "viewer"}
            ):
                raise ValueError("Invalid directory identity")
            if directory_user is not None:
                if str(uuid.UUID(username[3:])) != username[3:] or not isinstance(directory_user.get("displayName"), str):
                    raise ValueError("Directory identity requires a stable objectGUID and display name")
            user = (
                self._users.get(username) if directory_user is None
                else self.profiles.directory_login(directory_user)
            )
            if user is None or not user["enabled"]:
                raise ValueError("Enabled user not found")
            token = secrets.token_urlsafe(32)
            session = {
                "username": user["username"],
                "role": user["role"],
                "allowedStationIds": user["allowedStationIds"],
                "csrfToken": secrets.token_urlsafe(32),
                "expiresAt": time.time() + SESSION_LIFETIME_SECONDS,
            }
            if directory_user is not None:
                session["authSource"] = "directory"
                session["displayName"] = user["displayName"]
                session["expiresAt"] = time.time() + 15 * 60
            self._sessions[hashlib.sha256(token.encode("ascii")).hexdigest()] = session
            return token, dict(session)

    def get_session(self, token):
        if not token:
            return None
        session_key = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
        with self._lock:
            session = self._sessions.get(session_key)
            if session is None:
                return None
            if session.get("authSource") == "directory":
                profile = self.profiles.directory_user(session["username"])
                if session["expiresAt"] <= time.time() or not profile or not profile["enabled"]:
                    self._sessions.pop(session_key, None)
                    return None
                session["allowedStationIds"] = profile["allowedStationIds"]
                return dict(session)
            user = self._users.get(session["username"])
            if session["expiresAt"] <= time.time() or user is None or not user["enabled"]:
                self._sessions.pop(session_key, None)
                return None
            session["role"] = user["role"]
            session["allowedStationIds"] = user["allowedStationIds"]
            return dict(session)

    def revoke_session(self, token):
        if not token:
            return
        session_key = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
        with self._lock:
            self._sessions.pop(session_key, None)

    def revoke_user_sessions(self, username):
        with self._lock:
            for session_key, session in list(self._sessions.items()):
                if session["username"] == username:
                    self._sessions.pop(session_key, None)

    def login_allowed(self, client_key, now=None):
        current_time = now if now is not None else time.time()
        with self._lock:
            attempts = [
                attempt
                for attempt in self._failed_logins.get(client_key, [])
                if current_time - attempt < 900
            ]
            self._failed_logins[client_key] = attempts
            return len(attempts) < 10

    def record_login_failure(self, client_key, now=None):
        with self._lock:
            attempts = self._failed_logins.setdefault(client_key, [])
            attempts.append(now if now is not None else time.time())

    def clear_login_failures(self, client_key):
        with self._lock:
            self._failed_logins.pop(client_key, None)
