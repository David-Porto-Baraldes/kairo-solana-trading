"""Pure-stdlib Solana binary codecs: Base58, SPL Mint 82-byte risk decoder, and SPL Memo v2 Trade Ticket Transaction builder."""

from __future__ import annotations

import base64
import hashlib
import struct
from typing import Any

BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BASE58_MAP = {ch: idx for idx, ch in enumerate(BASE58_ALPHABET)}

SPL_TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
SPL_TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SPL_MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"


def b58encode(data: bytes) -> str:
    raw = bytes(data)
    leading_zeros = len(raw) - len(raw.lstrip(b"\x00"))
    num = int.from_bytes(raw, "big")
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num, 58)
        chars.append(BASE58_ALPHABET[rem])
    return ("1" * leading_zeros) + "".join(reversed(chars))


def b58decode_32(addr: str) -> bytes:
    if not isinstance(addr, str) or not (32 <= len(addr.strip()) <= 44):
        raise ValueError("Invalid Solana Base58 address length")
    s = addr.strip()
    leading_zeros = 0
    for ch in s:
        if ch == "1":
            leading_zeros += 1
        else:
            break
    num = 0
    for ch in s:
        val = BASE58_MAP.get(ch)
        if val is None:
            raise ValueError(f"Invalid Base58 character: {ch!r}")
        num = num * 58 + val
    body = b"" if num == 0 else num.to_bytes((num.bit_length() + 7) // 8, "big")
    out = (b"\x00" * leading_zeros) + body
    if len(out) != 32:
        raise ValueError(f"Expected 32-byte Solana public key/hash, got {len(out)} bytes")
    return out


def is_valid_solana_pubkey(addr: str) -> bool:
    try:
        b58decode_32(addr)
        return True
    except Exception:
        return False


def decode_spl_mint_risk(raw_data_b64: str, owner_program: str = SPL_TOKEN_PROGRAM_ID) -> dict[str, Any]:
    """Decode the 82-byte binary Solana SPL Mint layout to check execution counterparty risks (freeze/mint/T22)."""
    raw = base64.b64decode(raw_data_b64)
    if len(raw) < 82:
        raise ValueError(f"Account data too short for SPL Mint ({len(raw)} < 82 bytes)")
    mint_opt = struct.unpack_from("<I", raw, 0)[0]
    mint_auth = raw[4:36]
    supply_atomic = struct.unpack_from("<Q", raw, 36)[0]
    decimals = raw[44]
    is_initialized = bool(raw[45])
    freeze_opt = struct.unpack_from("<I", raw, 46)[0]
    freeze_auth = raw[50:82]

    if mint_opt not in (0, 1) or freeze_opt not in (0, 1):
        raise ValueError("Malformed SPL Mint COption tag")

    has_mint = mint_opt == 1
    has_freeze = freeze_opt == 1
    has_t22_ext = owner_program == SPL_TOKEN_2022_PROGRAM_ID and len(raw) > 82

    return {
        "owner_program": owner_program,
        "is_token_2022": owner_program == SPL_TOKEN_2022_PROGRAM_ID,
        "has_token2022_transfer_extensions": has_t22_ext,
        "is_initialized": is_initialized,
        "decimals": int(decimals),
        "supply_atomic": str(supply_atomic),
        "mint_authority_active": has_mint,
        "mint_authority": b58encode(mint_auth) if has_mint else None,
        "freeze_authority_active": has_freeze,
        "freeze_authority": b58encode(freeze_auth) if has_freeze else None,
    }


def encode_compact_u16(n: int) -> bytes:
    if not (0 <= n <= 0xFFFF):
        raise ValueError("compact-u16 out of range")
    out = bytearray()
    rem = n
    while True:
        elem = rem & 0x7F
        rem >>= 7
        if rem == 0:
            out.append(elem)
            break
        out.append(elem | 0x80)
    return bytes(out)


def build_unsigned_trade_journal_transaction(
    *,
    fee_payer_pubkey: str,
    recent_blockhash: str,
    memo_text: str,
) -> str:
    """
    Build a standards-compliant unsigned Solana Legacy Transaction invoking `SPL Memo v2`
    (`MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr`) so traders can stamp pre-trade Kelly risk tickets
    and RFC 6962 backtest Merkle roots on-chain via Solana Blinks (`sRFC 31`) or Phantom/Solflare!
    """
    payer_bytes = b58decode_32(fee_payer_pubkey)
    memo_prog_bytes = b58decode_32(SPL_MEMO_PROGRAM_ID)
    blockhash_bytes = b58decode_32(recent_blockhash)
    if payer_bytes == memo_prog_bytes:
        raise ValueError("Fee payer cannot be the SPL Memo program itself")

    memo_bytes = memo_text.encode("utf-8")
    if len(memo_bytes) > 566:
        raise ValueError("Memo payload exceeds safe single-transaction MTU (566 bytes)")

    header = bytes([1, 0, 1])
    accounts_section = encode_compact_u16(2) + payer_bytes + memo_prog_bytes
    ix = (
        bytes([1])
        + encode_compact_u16(1)
        + bytes([0])
        + encode_compact_u16(len(memo_bytes))
        + memo_bytes
    )
    instructions_section = encode_compact_u16(1) + ix
    message = header + accounts_section + blockhash_bytes + instructions_section
    tx_wire = encode_compact_u16(1) + (b"\x00" * 64) + message
    return base64.b64encode(tx_wire).decode("ascii")


def sha256_hex(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()
