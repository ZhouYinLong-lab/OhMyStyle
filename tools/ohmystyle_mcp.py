#!/usr/bin/env python3
"""Minimal MCP-style stdio server for the OhMyStyle Skill.

The server implements the JSON-RPC methods needed by MCP clients without
adding an SDK dependency: initialize, tools/list, and tools/call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ohmystyle_core import advance, compile_session, generate_session, match_styles, new_session, session_view
from session_store import MemorySessionStore, SQLiteSessionStore, SessionStore


SESSIONS: dict[str, dict[str, Any]] = {}
SESSION_STORE: SessionStore = MemorySessionStore()
SERVER_REPOSITORY: dict[str, Any] | None = None
SERVER_PROVIDER: dict[str, Any] | None = None


TOOLS = [
    {"name": "ohmystyle_start_session", "description": "Start a multi-turn OhMyStyle style selection session.", "inputSchema": {"type": "object", "properties": {"brief": {"type": "string"}, "session_id": {"type": "string"}}}},
    {"name": "ohmystyle_turn", "description": "Apply one confirmed content, detail, or style-selection turn.", "inputSchema": {"type": "object", "required": ["session_id"], "properties": {"session_id": {"type": "string"}, "update": {"type": "object"}}}},
    {"name": "ohmystyle_match_styles", "description": "Match the confirmed request to style packages.", "inputSchema": {"type": "object", "required": ["session_id"], "properties": {"session_id": {"type": "string"}, "limit": {"type": "integer"}}}},
    {"name": "ohmystyle_compile", "description": "Compile a confirmed session into a provider-neutral job.", "inputSchema": {"type": "object", "required": ["session_id"], "properties": {"session_id": {"type": "string"}, "model": {"type": "string"}}}},
    {"name": "ohmystyle_generate", "description": "Request generation through the provider configured on the MCP server.", "inputSchema": {"type": "object", "required": ["session_id"], "properties": {"session_id": {"type": "string"}}}},
]


def result(value: object, request_id: object) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "result": {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=2)}]}}


def error(message: str, request_id: object) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": message}}


def call_tool(name: str, arguments: dict[str, Any]) -> object:
    if name == "ohmystyle_start_session":
        if arguments.get("repository") is not None:
            raise ValueError("MCP clients cannot submit repositories; configure one on the server")
        session = new_session(arguments.get("brief", ""), arguments.get("session_id"), SERVER_REPOSITORY)
        session = SESSION_STORE.put(session)
        SESSIONS[session["session_id"]] = session
        return session_view(session)
    session_id = arguments.get("session_id")
    if not isinstance(session_id, str):
        raise ValueError("unknown session_id")
    try:
        session = SESSION_STORE.get(session_id)
    except KeyError as exc:
        raise ValueError("unknown session_id") from exc
    if name == "ohmystyle_turn":
        session = SESSION_STORE.put(advance(session, arguments.get("update", {})))
        SESSIONS[session_id] = session
        return session_view(session)
    if name == "ohmystyle_match_styles":
        candidates = match_styles(session.get("brief", ""), {**session.get("content", {}), **session.get("details", {})}, int(arguments.get("limit", 5)), session.get("repository"))
        session["style_candidates"] = candidates
        session["phase"] = "style_confirmation"
        session = SESSION_STORE.put(session)
        SESSIONS[session_id] = session
        return session_view(session)
    if name == "ohmystyle_compile":
        job = compile_session(session, arguments.get("model", "provider-neutral"))
        SESSION_STORE.put(session)
        return job
    if name == "ohmystyle_generate":
        if arguments.get("provider") is not None:
            raise ValueError("MCP clients cannot submit providers; configure one on the server")
        return generate_session(session, SERVER_PROVIDER)
    raise ValueError(f"unknown tool: {name}")


def handle(request: dict[str, Any]) -> dict[str, Any] | None:
    request_id = request.get("id")
    method = request.get("method")
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return result({"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "ohmystyle", "version": "1.0.0"}}, request_id)
    if method == "tools/list":
        return result({"tools": TOOLS}, request_id)
    if method == "tools/call":
        try:
            params = request.get("params", {})
            return result(call_tool(str(params.get("name")), params.get("arguments", {})), request_id)
        except Exception as exc:
            return error(str(exc), request_id)
    return error(f"method not found: {method}", request_id)


def serve() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider-config", type=Path)
    parser.add_argument("--repository-config", type=Path)
    parser.add_argument("--session-db", type=Path, help="SQLite file for durable sessions")
    args = parser.parse_args()
    global SESSION_STORE, SERVER_PROVIDER, SERVER_REPOSITORY
    SESSION_STORE = SQLiteSessionStore(args.session_db) if args.session_db else MemorySessionStore()
    SERVER_PROVIDER = json.loads(args.provider_config.read_text(encoding="utf-8")) if args.provider_config else None
    SERVER_REPOSITORY = json.loads(args.repository_config.read_text(encoding="utf-8")) if args.repository_config else None
    try:
        for line in sys.stdin:
            if not line.strip():
                continue
            try:
                response = handle(json.loads(line))
                if response is not None:
                    print(json.dumps(response, ensure_ascii=False), flush=True)
            except Exception as exc:
                print(json.dumps(error(str(exc), None), ensure_ascii=False), flush=True)
    finally:
        if isinstance(SESSION_STORE, SQLiteSessionStore):
            SESSION_STORE.close()


if __name__ == "__main__":
    serve()
