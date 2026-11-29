"""Печатает содержимое первого письма указанного ящика (для отладки)."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from claude_reg.crowmail import CrowMailClient

address, password = sys.argv[1], sys.argv[2]
client = CrowMailClient()
token = client.get_token(address, password)
for message in client.list_messages(token):
    full = client.get_message(token, message["id"])
    flat = (full.get("text") or "") + " " + " ".join(full.get("html") or [])
    print("SUBJECT:", message.get("subject"))
    print("TEXT:", (full.get("text") or "")[:800])
    print("CODES:", re.findall(r"\b\d{6}\b", flat)[:10])
    print("LINKS:", re.findall(r"https://claude\.ai/[^\s\"'<>]+", flat)[:3])
    print("HTML_HEAD:", (flat or "")[:500])
