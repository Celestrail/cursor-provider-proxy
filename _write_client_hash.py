import base64
import ctypes
import hashlib
import json
import sqlite3
from ctypes import wintypes
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def dpapi_decrypt(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_byte)))
    blob_out = DATA_BLOB()
    if not crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise SystemExit("DPAPI_DECRYPT_FAILED")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)

def load_secret() -> bytes:
    local_state = json.loads(Path(r"C:\Users\__USER__\AppData\Roaming\Cursor\Local State").read_text(encoding="utf-8"))
    encrypted_key = base64.b64decode(local_state["os_crypt"]["encrypted_key"])
    if not encrypted_key.startswith(b"DPAPI"):
        raise SystemExit("KEY_PREFIX_UNEXPECTED")
    key = dpapi_decrypt(encrypted_key[5:])
    db = sqlite3.connect(r"file:C:\Users\__USER__\AppData\Roaming\Cursor\User\globalStorage\state.vscdb?mode=ro", uri=True)
    raw = db.execute("SELECT value FROM ItemTable WHERE key = 'secret://cursorAuth/openAIKey'").fetchone()[0]
    db.close()
    blob = bytes(json.loads(raw)["data"])
    if not blob.startswith(b"v10"):
        raise SystemExit("SECRET_PREFIX_UNEXPECTED")
    return AESGCM(key).decrypt(blob[3:15], blob[15:], None)


if __name__ == "__main__":
    secret = load_secret()
    digest = hashlib.sha256(secret).hexdigest()
    out = Path(__file__).with_name("client-key.sha256")
    out.write_text(digest + "\n", encoding="utf-8")
    print("CLIENT_HASH_WRITTEN", len(secret), "sk" if secret.startswith(b"sk-") else "other")

