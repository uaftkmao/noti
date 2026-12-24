# -*- coding: utf-8 -*-
"""企业微信回调验签与 AES 加解密。

算法与腾讯官方示例一致：
    SHA1(sort(token, timestamp, nonce, encrypt))
    AES-256-CBC，key = Base64Decode(EncodingAESKey + "=")
    明文 = 16 字节随机串 + 4 字节网络序长度 + 消息 + receiveid
    PKCS#7 按 32 字节块补位

只依赖 cryptography，不依赖 AstrBot 的 Crypto 包。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


class WeComCryptoError(ValueError):
    """签名、Base64、AES 或 receiveid 不合法。"""


def _pkcs7_pad(data: bytes, block_size: int = 32) -> bytes:
    amount = block_size - (len(data) % block_size)
    if amount == 0:
        amount = block_size
    return data + bytes([amount]) * amount


def _pkcs7_unpad(data: bytes) -> bytes:
    if not data:
        raise WeComCryptoError("空密文")
    pad = data[-1]
    if pad < 1 or pad > 32 or pad > len(data):
        raise WeComCryptoError("PKCS#7 填充非法")
    return data[:-pad]


def _aes_key(encoding_aes_key: str) -> bytes:
    text = str(encoding_aes_key or "").strip()
    if len(text) != 43:
        raise WeComCryptoError("EncodingAESKey 必须是 43 位")
    try:
        key = base64.b64decode(text + "=")
    except Exception as error:  # noqa: BLE001
        raise WeComCryptoError(f"EncodingAESKey 不是合法 Base64：{error}") from error
    if len(key) != 32:
        raise WeComCryptoError("EncodingAESKey 解码后不是 32 字节")
    return key


@dataclass
class WeComCrypto:
    token: str
    encoding_aes_key: str
    receive_id: str = ""

    def __post_init__(self) -> None:
        if not self.token:
            raise WeComCryptoError("Token 不能为空")
        self._key = _aes_key(self.encoding_aes_key)
        self._receive_id = str(self.receive_id or "")

    def signature(self, timestamp: str, nonce: str, encrypt: str) -> str:
        items = sorted([str(self.token), str(timestamp), str(nonce), str(encrypt)])
        return hashlib.sha1("".join(items).encode("utf-8")).hexdigest()

    def verify_signature(self, msg_signature: str, timestamp: str, nonce: str, encrypt: str) -> bool:
        expected = self.signature(timestamp, nonce, encrypt)
        return hmac.compare_digest(expected, str(msg_signature or "").lower())

    def decrypt(self, encrypt: str, msg_signature: str, timestamp: str, nonce: str) -> str:
        if not self.verify_signature(msg_signature, timestamp, nonce, encrypt):
            raise WeComCryptoError("签名校验失败")
        try:
            ciphertext = base64.b64decode(encrypt)
        except Exception as error:  # noqa: BLE001
            raise WeComCryptoError(f"密文不是合法 Base64：{error}") from error
        if len(ciphertext) % 16:
            raise WeComCryptoError("密文长度不是 16 的倍数")
        decryptor = Cipher(algorithms.AES(self._key), modes.CBC(self._key[:16])).decryptor()
        plain = _pkcs7_unpad(decryptor.update(ciphertext) + decryptor.finalize())
        if len(plain) < 20:
            raise WeComCryptoError("解密结果过短")
        random_prefix = plain[:16]
        del random_prefix
        (length,) = struct.unpack("!I", plain[16:20])
        message = plain[20:20 + length]
        receive_id = plain[20 + length:].decode("utf-8", "replace")
        if self._receive_id and receive_id != self._receive_id:
            raise WeComCryptoError(f"receiveid 不匹配：{receive_id!r}")
        return message.decode("utf-8")

    def encrypt(self, message: str, timestamp: str = "", nonce: str = "") -> str:
        """给测试和回复用；生产主要在解密侧。"""
        timestamp = timestamp or str(int(__import__("time").time()))
        nonce = nonce or secrets.token_hex(8)
        body = message.encode("utf-8")
        plain = (
            secrets.token_bytes(16)
            + struct.pack("!I", len(body))
            + body
            + self._receive_id.encode("utf-8")
        )
        encryptor = Cipher(algorithms.AES(self._key), modes.CBC(self._key[:16])).encryptor()
        ciphertext = encryptor.update(_pkcs7_pad(plain)) + encryptor.finalize()
        return base64.b64encode(ciphertext).decode("ascii")

    def encrypt_response(self, message: str, *, timestamp: str = "", nonce: str = "") -> str:
        """企业微信智能机器人响应：加密 JSON，带 msgsignature/timestamp/nonce。"""
        timestamp = timestamp or str(int(__import__("time").time()))
        nonce = nonce or secrets.token_hex(8)
        encrypt = self.encrypt(message, timestamp=timestamp, nonce=nonce)
        return json.dumps(
            {
                "encrypt": encrypt,
                "msgsignature": self.signature(timestamp, nonce, encrypt),
                "timestamp": timestamp,
                "nonce": nonce,
            },
            ensure_ascii=False,
        )

    def verify_url(self, msg_signature: str, timestamp: str, nonce: str, echostr: str) -> str:
        """GET 验证：echostr 本身是密文，解密后原样返回。"""
        return self.decrypt(echostr, msg_signature, timestamp, nonce)


def parse_encrypted_json(payload: bytes | str) -> str:
    """企业微信智能机器人回调 body 通常为 {"encrypt": "..."}。"""
    try:
        data = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    except Exception as error:  # noqa: BLE001
        raise WeComCryptoError(f"回调不是 JSON：{error}") from error
    if not isinstance(data, dict):
        raise WeComCryptoError("回调 JSON 不是对象")
    encrypt = str(data.get("encrypt") or "")
    if not encrypt:
        raise WeComCryptoError("回调 JSON 缺少 encrypt")
    return encrypt


def extract_encrypted_xml(payload: bytes | str) -> str:
    """自建应用 XML 回调使用 <Encrypt>...</Encrypt>。"""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise WeComCryptoError(f"回调不是合法 XML：{error}") from error
    node = root.find("Encrypt")
    if node is None or not (node.text or "").strip():
        raise WeComCryptoError("XML 回调缺少 Encrypt")
    return node.text.strip()


def parse_message_json(plain: str) -> dict[str, Any]:
    try:
        data = json.loads(plain)
    except json.JSONDecodeError as error:
        raise WeComCryptoError(f"解密后的消息不是 JSON：{error}") from error
    if not isinstance(data, dict):
        raise WeComCryptoError("解密后的消息不是对象")
    return data
