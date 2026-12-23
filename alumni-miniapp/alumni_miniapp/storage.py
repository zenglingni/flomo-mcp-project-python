"""证件文件存储：落盘、删除、路径解析。

安全边界
--------
- 证件原图只进 ``data/private/``，该目录不挂载 StaticFiles，只能走带 token 的审核接口读；
- 文件名一律服务端生成（只保留扩展名），不采信客户端文件名，避免路径穿越；
- 删除只允许落在 private 目录内的相对路径，防止越界删文件。
"""
from __future__ import annotations

import uuid
from pathlib import Path

from alumni_miniapp.config import CERT_SUFFIXES, MAX_CERT_BYTES, PRIVATE_DIR


class CertRejected(Exception):
    """证件文件不合法（类型/大小/空文件），由调用方转成 422。"""


def _resolve_dir(target_dir: str | Path | None) -> Path:
    return Path(target_dir) if target_dir else PRIVATE_DIR


def _safe_suffix(filename: str) -> str:
    """只取扩展名并校验白名单；其余部分一律丢弃。"""
    suffix = Path(filename or "").suffix.lower()
    if suffix not in CERT_SUFFIXES:
        raise CertRejected(f"证件只支持 {'/'.join(s.lstrip('.') for s in CERT_SUFFIXES)} 图片")
    return suffix


def save_cert(
    content: bytes,
    filename: str,
    *,
    owner: str,
    stamp: str,
    target_dir: str | Path | None = None,
) -> str:
    """把证件原图写进 private 目录。

    :param content: 文件字节
    :param filename: 客户端文件名（只用于取扩展名）
    :param owner: 归属标识（用户 id 或 openid），进文件名便于排查
    :param stamp: 时间戳字符串（由调用方注入，测试不依赖真实时钟）
    :param target_dir: 目标目录，默认 ``config.PRIVATE_DIR``
    :return: 相对 private 目录的文件名（入库用的就是这个相对路径）
    """
    if not content:
        raise CertRejected("证件图片为空，请重新拍照上传")
    if len(content) > MAX_CERT_BYTES:
        raise CertRejected("证件图片超过 5MB，请压缩后重新上传")
    suffix = _safe_suffix(filename)

    directory = _resolve_dir(target_dir)
    directory.mkdir(parents=True, exist_ok=True)
    safe_owner = "".join(ch for ch in str(owner) if ch.isalnum() or ch in "-_")[:24] or "u"
    safe_stamp = "".join(ch for ch in stamp if ch.isdigit())
    name = f"{safe_owner}_{safe_stamp}_{uuid.uuid4().hex[:8]}{suffix}"
    (directory / name).write_bytes(content)
    return name


def cert_path(rel_path: str, target_dir: str | Path | None = None) -> Path:
    """把库里的相对路径还原成绝对路径；越界路径直接拒绝。"""
    base = _resolve_dir(target_dir).resolve()
    candidate = (base / rel_path).resolve()
    if base != candidate and base not in candidate.parents:
        raise CertRejected("证件路径越界，已拒绝访问")
    return candidate


def delete_cert(rel_path: str, target_dir: str | Path | None = None) -> bool:
    """删除证件原图。

    :return: ``True`` 表示本次确实删除了文件，``False`` 表示文件本来就不存在
    """
    path = cert_path(rel_path, target_dir)
    if not path.exists():
        return False
    path.unlink()
    return True
