"""Validate installed HTTPS configuration without changing a running installation."""

import argparse
import json
import os
import socket
import ssl
import threading
from pathlib import Path


def validate_tls(certificate, private_key, ca_file, server_name):
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.minimum_version = ssl.TLSVersion.TLSv1_2
    server_context.load_cert_chain(certificate, private_key)
    client_context = ssl.create_default_context(cafile=ca_file or None)
    client_context.minimum_version = ssl.TLSVersion.TLSv1_2
    for hostname in dict.fromkeys((server_name, "localhost")):
        errors = []
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(5)

            def handshake():
                try:
                    connection, _ = listener.accept()
                    with connection:
                        connection.settimeout(5)
                        with server_context.wrap_socket(connection, server_side=True) as tls:
                            if tls.recv(1) != b"x":
                                raise RuntimeError("TLS validation handshake payload was not received")
                            tls.sendall(b"x")
                except (OSError, RuntimeError) as error:
                    errors.append(error)

            thread = threading.Thread(target=handshake)
            thread.start()
            try:
                with socket.create_connection(listener.getsockname(), timeout=5) as connection:
                    with client_context.wrap_socket(connection, server_hostname=hostname) as tls:
                        tls.sendall(b"x")
                        if tls.recv(1) != b"x":
                            raise RuntimeError("TLS validation response was not received")
            finally:
                thread.join(timeout=6)
            if thread.is_alive():
                raise RuntimeError("TLS validation listener did not stop")
            if errors:
                raise RuntimeError(f"TLS validation failed for {hostname}: {errors[0]}")


def load_deployment(data_directory):
    directory = Path(data_directory).resolve()
    path = directory / "deployment.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or config.get("formatVersion") != 1:
        raise ValueError("Unsupported deployment format")
    for key in ("programDirectory", "pythonPath", "certificateFile", "privateKeyFile"):
        if not isinstance(config.get(key), str) or not Path(config[key]).is_absolute():
            raise ValueError(f"{key} must be an absolute path")
        exists = Path(config[key]).is_dir() if key == "programDirectory" else Path(config[key]).is_file()
        if not exists:
            raise ValueError(f"{key} does not identify an existing {'directory' if key == 'programDirectory' else 'file'}")
    program = Path(config["programDirectory"]).resolve()
    if directory.is_relative_to(program) or program.is_relative_to(directory):
        raise ValueError("Program and data directories must be separate, non-nested folders")
    if config.get("host") not in {"0.0.0.0", "127.0.0.1", "localhost"}:
        raise ValueError("host must allow the local collector: 0.0.0.0, 127.0.0.1 or localhost")
    port = config.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    name = config.get("serverName")
    if not isinstance(name, str) or not name or len(name) > 253 or any(
        character.isspace() or character in "/\\:@?#" for character in name
    ):
        raise ValueError("serverName must be a certificate DNS name or IPv4 address")
    ca_file = config.get("caFile") or ""
    if not isinstance(ca_file, str) or (ca_file and not Path(ca_file).is_absolute()):
        raise ValueError("caFile must be an absolute path or empty for system trust")
    validate_tls(config["certificateFile"], config["privateKeyFile"], ca_file, name)
    return config


def configure_environment(data_directory=None):
    directory = data_directory or os.environ.get("WEATHER_DATA_DIR")
    if not directory:
        return None
    if not Path(directory).is_absolute():
        raise ValueError("Data directory must be absolute")
    config = load_deployment(directory)
    os.environ.update({
        "WEATHER_DATA_DIR": str(Path(directory).resolve()),
        "WEATHER_REQUIRE_HTTPS": "1",
        "WEATHER_APP_HOST": config["host"],
        "WEATHER_APP_PORT": str(config["port"]),
        "WEATHER_SERVER_NAME": config["serverName"],
        "WEATHER_TLS_CERT_FILE": config["certificateFile"],
        "WEATHER_TLS_KEY_FILE": config["privateKeyFile"],
        "WEATHER_TLS_CA_FILE": config.get("caFile") or "",
    })
    return config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-directory", required=True, type=Path)
    args = parser.parse_args()
    load_deployment(args.data_directory)
    print("Deployment format and trusted HTTPS certificate validated.")


if __name__ == "__main__":
    main()
