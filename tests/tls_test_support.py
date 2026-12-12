"""Generate ephemeral certificates in memory, without touching Windows stores."""

import base64
import json
import subprocess


def _der_length(value):
    if value < 128:
        return bytes([value])
    encoded = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(encoded)]) + encoded


def _integer(value):
    raw = base64.b64decode(value).lstrip(b"\0") or b"\0"
    if raw[0] & 0x80:
        raw = b"\0" + raw
    return b"\x02" + _der_length(len(raw)) + raw


def _pem(label, value):
    encoded = base64.b64encode(value).decode("ascii")
    lines = "\n".join(encoded[index:index + 64] for index in range(0, len(encoded), 64))
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n"


def create_certificate(directory, *, expired=False, names=("localhost", "weather.example.test")):
    # CertificateRequest operates entirely in memory; no machine/user store writes.
    script = r"""
$ErrorActionPreference = 'Stop'
$rsa = [Security.Cryptography.RSA]::Create(2048)
$request = [Security.Cryptography.X509Certificates.CertificateRequest]::new(
    'CN=Weather release acceptance test', $rsa, [Security.Cryptography.HashAlgorithmName]::SHA256,
    [Security.Cryptography.RSASignaturePadding]::Pkcs1)
$san = [Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
foreach ($name in NAMES) { $san.AddDnsName($name) }
$request.CertificateExtensions.Add($san.Build())
$cert = $request.CreateSelfSigned([DateTimeOffset]::UtcNow.AddDays(-2), [DateTimeOffset]::UtcNow.AddDays(EXPIRY))
$parameters = $rsa.ExportParameters($true)
$result = @{ certificate = [Convert]::ToBase64String($cert.RawData) }
foreach ($field in @('Modulus','Exponent','D','P','Q','DP','DQ','InverseQ')) {
    $result[$field] = [Convert]::ToBase64String($parameters.$field)
}
$result | ConvertTo-Json -Compress
$cert.Dispose()
$rsa.Dispose()
"""
    script = script.replace("NAMES", "@(" + ",".join("'" + name + "'" for name in names) + ")")
    script = script.replace("EXPIRY", "-1" if expired else "2")
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        capture_output=True, text=True, timeout=30, check=True,
    )
    fields = json.loads(result.stdout)
    content = b"\x02\x01\x00" + b"".join(
        _integer(fields[key]) for key in ("Modulus", "Exponent", "D", "P", "Q", "DP", "DQ", "InverseQ")
    )
    private = b"\x30" + _der_length(len(content)) + content
    certificate = directory / "test-certificate.pem"
    key = directory / "test-private-key.pem"
    certificate.write_text(_pem("CERTIFICATE", base64.b64decode(fields["certificate"])), encoding="ascii")
    key.write_text(_pem("RSA PRIVATE KEY", private), encoding="ascii")
    return certificate, key
