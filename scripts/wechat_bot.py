#!/usr/bin/env python3
"""
wechat_bot.py — 通过微信 ilink AI Bot 平台将 agent.py 接入微信

基于 Smoky 逆向的 ilink 协议：
  https://medium.com/@gymayong/我逆向了腾讯微信-ilink-协议...

工作原理：
  1. 首次运行：调用 ilink 接口获取登录二维码，用微信扫码
  2. 扫码后获得 bot_token，持久化到 config.json
  3. 长轮询 getupdates 接口接收消息
  4. 把消息交给 agent.py 处理，把回复通过 sendmessage 发回
  5. 可主动调用 WeChatBot.push(text) 发送消息（如日报推送）

注意事项（来自文章踩坑总结）：
  - 需要用户至少先给 bot 发一条消息，才能获取 context_token
  - context_token 必须持久化保存，每次 getupdates 都会刷新它
  - sendmessage 成功时响应体是 {}，不代表失败
  - 不支持群消息，只能 1 对 1

用法：
  python3 wechat_bot.py          # 正常运行（长轮询）
  python3 wechat_bot.py --login  # 强制重新扫码登录
  python3 wechat_bot.py --push "消息内容"  # 主动推送一条消息后退出
  python3 wechat_bot.py --test   # 测试 token 连通性

配置（config.json）:
  wechat_bot_token     : 扫码后自动保存，无需手动填写
  wechat_context_token : 从用户消息中自动获取，无需手动填写
  wechat_to_user_id    : 接收推送的用户 ilink_user_id（首次收到消息后自动保存）
"""

import argparse
import base64
import io
import json
import logging
import os
import random
import re
import sys
import threading
import time
import tempfile
import uuid
import datetime as _dt
from pathlib import Path

import httpx
import qrcode  # pip install qrcode[pil]

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from telecom_agent.paths import CONFIG_PATH
from telecom_agent.config import ConfigStore
from telecom_agent.i18n import t

import agent

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("wechat_bot")

# ── ilink 接口常量 ─────────────────────────────────────────────────────────────

ILINK_BASE = "https://ilinkai.weixin.qq.com"

_ANSI_RE = re.compile(r'\x1b\[[0-9;]*[mKABCDEFGHJKST]')
_TMP_DIR = Path(tempfile.mkdtemp(prefix="telecom_wechat_"))


# ── ilink HTTP 客户端 ──────────────────────────────────────────────────────────

class ILinkClient:
    """封装 ilink 协议的 HTTP 请求层。"""

    def __init__(self, token: str):
        self.token = token
        self._cursor: str = ""  # getupdates 的游标

    # ---- 辅助 ----------------------------------------------------------------

    def _headers(self) -> dict:
        """生成每次请求的随机 UIN 头。"""
        uin = base64.b64encode(str(random.randint(0, 0xFFFFFFFF)).encode()).decode()
        return {
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "Authorization": f"Bearer {self.token}",
            "X-WECHAT-UIN": uin,
        }

    def _post(self, endpoint: str, body: dict) -> dict:
        """POST 到 ilink bot 接口，自动注入 base_info 和 Content-Length。"""
        body["base_info"] = {"channel_version": "1.0.3"}
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = self._headers()
        headers["Content-Length"] = str(len(raw))
        resp = httpx.post(
            f"{ILINK_BASE}/ilink/bot/{endpoint}",
            content=raw,
            headers=headers,
            timeout=35,
        )
        text = resp.text.strip()
        if text and text != "{}":
            return resp.json()
        return {"ret": 0}

    # ---- 消息接收 -------------------------------------------------------------

    def get_updates(self) -> list[dict]:
        """长轮询拉取新消息，自动更新游标，返回消息列表。"""
        result = self._post("getupdates", {"get_updates_buf": self._cursor})
        self._cursor = result.get("get_updates_buf", self._cursor)
        msgs = result.get("msgs", [])
        return msgs if isinstance(msgs, list) else []

    # ---- 消息发送 -------------------------------------------------------------

    def send(self, text: str, to_user_id: str = "", context_token: str = "") -> dict:
        """发送文本消息。必须有 context_token。"""
        return self._post("sendmessage", {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": f"bot-{uuid.uuid4().hex[:12]}",
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token,
                "item_list": [{"type": 1, "text_item": {"text": text}}],
            }
        })

    def send_typing(self, context_token: str) -> None:
        """发送"正在输入"状态。"""
        try:
            cfg = _load_cfg()
            ticket = cfg.get("wechat_typing_ticket", "")
            if not ticket:
                # 获取 typing ticket
                r = self._post("getconfig", {})
                ticket = r.get("typing_ticket", "")
            if ticket:
                self._post("sendtyping", {
                    "context_token": context_token,
                    "typing_ticket": ticket,
                })
        except Exception:
            pass  # typing 失败不影响主流程


# ── 登录流程 ──────────────────────────────────────────────────────────────────

def do_login() -> tuple[str, str, str]:
    """
    执行扫码登录流程，返回 (bot_token, account_id, user_id)。
    在终端打印二维码，等待用户扫码确认。
    """
    print(t("bots.wechat.getting_qr"))
    resp = httpx.get(f"{ILINK_BASE}/ilink/bot/get_bot_qrcode?bot_type=3", timeout=15)
    resp.raise_for_status()
    data = resp.json()
    qrcode_key = data["qrcode"]
    qrcode_url = data["qrcode_img_content"]

    # 在终端打印 ASCII 二维码
    qr = qrcode.QRCode(border=1)
    qr.add_data(qrcode_url)
    qr.make(fit=True)
    print(t("bots.wechat.scan_qr"))
    qr.print_ascii(invert=True)
    print(t("bots.wechat.qr_link", url=qrcode_url))

    print(t("bots.wechat.waiting_scan"))
    poll_count = 0
    while True:
        poll_count += 1
        try:
            status_resp = httpx.get(
                f"{ILINK_BASE}/ilink/bot/get_qrcode_status?qrcode={qrcode_key}",
                headers={"iLink-App-ClientVersion": "1"},
                timeout=40,
            )
            try:
                status = status_resp.json()
            except Exception:
                logger.warning(t("bots.wechat.invalid_qr_response", attempt=poll_count, status=status_resp.status_code))
                time.sleep(2)
                continue
        except httpx.ReadTimeout:
            # 正常行为，继续轮询
            continue
        except Exception as e:
            logger.warning(t("bots.wechat.qr_retry", error=e))
            time.sleep(2)
            continue

        s = status.get("status", "")
        if s == "scaned":
            print(t("bots.wechat.confirm_scan"))
        elif s == "confirmed":
            bot_token  = status["bot_token"]
            account_id = status.get("ilink_bot_id", "")
            user_id    = status.get("ilink_user_id", "")
            print(t("bots.wechat.logged_in"))
            return bot_token, account_id, user_id
        elif s == "expired":
            raise RuntimeError(t("bots.wechat.qr_expired"))
        time.sleep(2)


# ── 配置读写 ──────────────────────────────────────────────────────────────────

def _load_cfg() -> dict:
    store = ConfigStore()
    store.reload_if_changed()
    return store.raw()


def _save_cfg(cfg: dict) -> None:
    ConfigStore().update(cfg)


def _save_wechat_fields(**kwargs) -> None:
    """更新 config.json 中的微信相关字段。"""
    ConfigStore().update(kwargs)


# ── 会话管理 ──────────────────────────────────────────────────────────────────

_sess: dict = {}
_sess_lock = threading.Lock()


def _get_or_create_session() -> dict:
    with _sess_lock:
        if not _sess:
            agent_cfg = agent.load_agent_config()
            _sess.update({
                "messages":   [],
                "model_box":  [agent_cfg["model"]],
                "client_box": [agent._make_client(agent_cfg)],
            })
    return _sess


def _init_messages(sess: dict) -> None:
    agent.refresh_system_prompt(
        sess["messages"], agent.build_date_context(),
        "\n\n## Runtime: WeChat Bot\nPython execution is unavailable here; "
        "only the local host terminal can approve exact code.",
    )


def _capture_turn(sess: dict, user_text: str) -> str:
    """运行一轮对话，返回 Agent 回复文本。"""
    _init_messages(sess)
    turn_start = len(sess["messages"])
    sess["messages"].append({"role": "user", "content": user_text})

    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        agent._run_one_turn(
            sess["client_box"][0],
            sess["model_box"][0],
            sess["messages"],
        )
    finally:
        sys.stdout = old_stdout

    return agent.get_turn_reply(sess["messages"], turn_start)


def _model_supports_vision(model: str) -> bool:
    m = (model or "").lower()
    return any(kw in m for kw in [
        "vision", "gpt-4o", "gpt-4-turbo", "claude-3", "claude-4",
        "gemini", "qwen-vl", "qwen3vl", "glm-4v", "internvl",
        "sonnet-4", "opus-4", "haiku-4",
    ])


def _capture_turn_multimodal(sess: dict, content: list) -> str:
    _init_messages(sess)
    turn_start = len(sess["messages"])
    sess["messages"].append({"role": "user", "content": content})

    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        agent._run_one_turn(
            sess["client_box"][0],
            sess["model_box"][0],
            sess["messages"],
        )
    finally:
        sys.stdout = old_stdout

    return agent.get_turn_reply(sess["messages"], turn_start)


def _guess_suffix_from_url(url: str, default: str = ".bin") -> str:
    path = url.split("?")[0]
    suffix = Path(path).suffix.lower()
    return suffix or default


def _guess_suffix_from_content_type(content_type: str, media_type: str = "file") -> str:
    ct = (content_type or "").lower()
    if "jpeg" in ct:
        return ".jpg"
    if "png" in ct:
        return ".png"
    if "webp" in ct:
        return ".webp"
    if "gif" in ct:
        return ".gif"
    if "pdf" in ct:
        return ".pdf"
    if "mpeg" in ct:
        return ".mp3"
    if "wav" in ct:
        return ".wav"
    if "mp4" in ct:
        return ".mp4"
    if "ogg" in ct:
        return ".ogg"
    if "plain" in ct:
        return ".txt"
    if media_type == "audio":
        return ".m4a"
    if media_type == "image":
        return ".jpg"
    return ".bin"


def _download_media(url: str, media_type: str = "file", filename: str = "") -> Path:
    if not url:
        raise RuntimeError(t("bots.wechat.empty_media_url"))
    resp = httpx.get(url, timeout=60, follow_redirects=True)
    resp.raise_for_status()
    name = (filename or "").strip()
    if not name:
        suffix = _guess_suffix_from_url(url, default="")
        if not suffix:
            suffix = _guess_suffix_from_content_type(resp.headers.get("content-type", ""), media_type=media_type)
        name = f"wechat_media_{int(time.time())}{suffix}"
    save_path = _TMP_DIR / name
    save_path.write_bytes(resp.content)
    return save_path


def _extract_url_from_media_blob(blob: dict) -> str:
    if not isinstance(blob, dict):
        return ""
    # Doc-first: OpenClaw/iLink official wrappers may expose these direct URL fields.
    for key in ("url", "download_url", "file_url"):
        val = blob.get(key)
        if isinstance(val, str) and val.startswith(("http://", "https://")):
            return val
    # Common nested key in iLink message schema.
    media = blob.get("media")
    if isinstance(media, dict):
        for key in ("url", "download_url", "file_url"):
            val = media.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
    # Compatibility fallback for non-standard gateways.
    for val in blob.values():
        if isinstance(val, str) and val.startswith(("http://", "https://")):
            return val
        if isinstance(val, dict):
            nested = _extract_url_from_media_blob(val)
            if nested:
                return nested
    return ""


def _extract_message_payload(item_list: list[dict]) -> tuple[str, dict | None]:
    text = ""
    media: dict | None = None
    for item in item_list:
        try:
            itype = int(item.get("type"))
        except Exception:
            itype = 0
        if itype == 1 and not text:
            text = item.get("text_item", {}).get("text", "").strip()
            continue
        if media is not None:
            continue

        # Official item mapping:
        # 2=image_item, 3=voice_item, 4=file_item, 5=video_item
        if itype == 2:
            blob = item.get("image_item", {}) if isinstance(item.get("image_item", {}), dict) else {}
            media = {
                "type": "image",
                "url": _extract_url_from_media_blob(blob),
                "filename": str(blob.get("file_name", "") or blob.get("name", "") or "").strip(),
                "stt_text": "",
            }
            continue

        if itype == 3:
            blob = item.get("voice_item", {}) if isinstance(item.get("voice_item", {}), dict) else {}
            stt_text = str(blob.get("text", "") or "").strip()
            media = {
                "type": "audio",
                "url": _extract_url_from_media_blob(blob),
                "filename": str(blob.get("file_name", "") or blob.get("name", "") or "").strip(),
                "stt_text": stt_text,
            }
            continue

        if itype == 4:
            blob = item.get("file_item", {}) if isinstance(item.get("file_item", {}), dict) else {}
            media = {
                "type": "file",
                "url": _extract_url_from_media_blob(blob),
                "filename": str(blob.get("file_name", "") or blob.get("name", "") or "").strip(),
                "stt_text": "",
            }
            continue

        if itype == 5:
            blob = item.get("video_item", {}) if isinstance(item.get("video_item", {}), dict) else {}
            media = {
                "type": "video",
                "url": _extract_url_from_media_blob(blob),
                "filename": str(blob.get("file_name", "") or blob.get("name", "") or "").strip(),
                "stt_text": "",
            }
            continue

    return text, media


def _build_parser_context(local_path: Path, media_type: str = "file", max_chars: int = 3000) -> tuple[str, str]:
    from telecom_agent.agent.tools import _detect_missing_parse_backend

    try:
        strategy = "auto"
        if media_type == "image":
            strategy = "paddleocr"
        elif media_type == "audio":
            strategy = "whisper"
        parse_result = agent.tool_parse_local_file(
            str(local_path),
            max_chars=4000,
            start_page=1,
            strategy=strategy,
        )
        if not (parse_result or {}).get("ok") and strategy in {"paddleocr", "whisper"}:
            parse_result = agent.tool_parse_local_file(
                str(local_path),
                max_chars=4000,
                start_page=1,
                strategy="auto",
            )
        extracted = (parse_result or {}).get("content", "")
        if extracted:
            parser_name = parse_result.get("parser", "unknown")
            return (
                t("bots.media.extracted", parser=parser_name, content=extracted[:max_chars]),
                "",
            )
        err = (parse_result or {}).get("error", "")
        warnings = (parse_result or {}).get("warnings") or []
        backend = _detect_missing_parse_backend(parse_result or {})
        if backend:
            warn_text = "; ".join(str(x) for x in warnings if x)
            return (
                t("bots.media.missing_backend", detail=warn_text or err or t("bots.media.backend_unavailable"), backend=backend),
                "",
            )
        return "", (err or ("; ".join(str(x) for x in warnings if x) or t("bots.media.empty_parse")))
    except Exception as ex:
        return "", str(ex)


# ── 消息处理 ──────────────────────────────────────────────────────────────────

_reply_lock = threading.Lock()


def handle_message(client: ILinkClient, msg: dict) -> None:
    """处理一条收到的微信消息，调用 agent 并回复。"""
    cfg = _load_cfg()
    if not cfg.get("wechat_enabled", True):
        return

    ctx_token   = msg.get("context_token", "")
    from_user   = msg.get("from_user_id", "")
    item_list   = msg.get("item_list", [])

    text, media = _extract_message_payload(item_list)
    if not ctx_token or (not text and media is None):
        return

    # 保存 context_token 和 to_user_id（供主动推送使用）
    _save_wechat_fields(
        wechat_context_token=ctx_token,
        wechat_to_user_id=from_user,
    )

    if text:
        logger.info(t("bots.wechat.received_text", user_id=from_user[:8]))
    else:
        logger.info(t("bots.wechat.received_media", user_id=from_user[:8], media_type=(media or {}).get("type", "unknown")))

    # 发送"正在输入"状态
    client.send_typing(ctx_token)

    # 调用 agent 处理
    if _reply_lock.locked():
        client.send(t("bots.busy"), to_user_id=from_user, context_token=ctx_token)
        return

    with _reply_lock:
        try:
            sess  = _get_or_create_session()
            model = sess["model_box"][0]
            reply = ""
            if media is not None:
                media_type = media.get("type", "file")
                media_url = media.get("url", "")
                stt_text = str(media.get("stt_text", "") or "").strip()

                # Voice item may include platform STT text even when no direct media URL is exposed.
                if media_type == "audio" and not media_url and stt_text:
                    prompt = t("bots.media.voice_transcript", text=stt_text)
                    if text:
                        prompt += t("bots.media.caption", text=text)
                    reply = _capture_turn(sess, prompt)
                    _send_chunks(client, reply, from_user, ctx_token)
                    return

                if not media_url:
                    raise RuntimeError(t("bots.wechat.unavailable_media_url"))

                local_path = _download_media(
                    media_url,
                    media_type=media_type,
                    filename=media.get("filename", ""),
                )
                if media_type == "image" and _model_supports_vision(model):
                    img_bytes = local_path.read_bytes()
                    b64 = base64.b64encode(img_bytes).decode()
                    content: list = []
                    if text:
                        content.append({"type": "text", "text": text})
                    else:
                        content.append({"type": "text", "text": t("bots.media.image_prompt")})
                    if agent._is_anthropic_model(model):
                        content.append({
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/jpeg", "data": b64},
                        })
                    else:
                        content.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                        })
                    reply = _capture_turn_multimodal(sess, content)
                else:
                    parsed_ctx, parse_err = _build_parser_context(local_path, media_type=media.get("type", "file"))
                    user_text = t("bots.wechat.file_context", media_type=media.get("type", "file"), name=local_path.name, path=local_path, size=local_path.stat().st_size // 1024)
                    if parsed_ctx:
                        user_text += parsed_ctx
                    else:
                        user_text += t("bots.media.parse_error", error=parse_err)
                    if text:
                        user_text += t("bots.media.caption", text=text)
                    user_text += t("bots.media.use_extracted")
                    reply = _capture_turn(sess, user_text)
            else:
                reply = _capture_turn(sess, text)
            # 微信消息长度限制约 4096，超出则分段发送
            _send_chunks(client, reply, from_user, ctx_token)
        except Exception as e:
            logger.error(t("bots.error", error=e))
            try:
                client.send(t("bots.error", error=e), to_user_id=from_user, context_token=ctx_token)
            except Exception:
                pass


def _send_chunks(client: ILinkClient, text: str, to_user: str, ctx_token: str,
                 max_len: int = 3000) -> None:
    """将长文本分段发送（微信单条消息有长度限制）。"""
    while text:
        chunk = text[:max_len]
        text  = text[max_len:]
        client.send(chunk, to_user_id=to_user, context_token=ctx_token)
        if text:
            time.sleep(0.3)  # 避免发送过快


# ── 主循环 ────────────────────────────────────────────────────────────────────

def run_bot(client: ILinkClient) -> None:
    """主消息循环：长轮询接收消息并处理。"""
    logger.info(t("bots.wechat.started"))
    cfg = _load_cfg()
    to_user = cfg.get("wechat_to_user_id", "")
    ctx_token = cfg.get("wechat_context_token", "")

    # 启动通知
    if to_user and ctx_token:
        startup_time = _dt.datetime.now().strftime("%H:%M")
        try:
            client.send(
                t("bots.wechat.online", time=startup_time),
                to_user_id=to_user,
                context_token=ctx_token,
            )
        except Exception:
            pass

    consecutive_errors = 0
    while True:
        try:
            msgs = client.get_updates()
            consecutive_errors = 0
            for msg in msgs:
                threading.Thread(
                    target=handle_message,
                    args=(client, msg),
                    daemon=True,
                ).start()
        except httpx.ReadTimeout:
            # 长轮询正常超时，继续
            pass
        except Exception as e:
            consecutive_errors += 1
            wait = min(5 * consecutive_errors, 60)
            logger.warning(t("bots.wechat.poll_retry", count=consecutive_errors, seconds=wait, error=e))
            time.sleep(wait)


# ── WeChatBot 封装类（供外部调用主动推送） ─────────────────────────────────────

class WeChatBot:
    """
    简洁封装，供 daily_report.py / remind_check.py 等外部脚本调用。
    只要 config.json 里有 wechat_bot_token + wechat_context_token + wechat_to_user_id
    就能直接 push 消息。
    """

    def __init__(self, token: str, to_user_id: str, context_token: str):
        self._client       = ILinkClient(token)
        self._to_user_id   = to_user_id
        self._context_token = context_token

    @classmethod
    def from_config(cls, cfg_path: str | None = None) -> "WeChatBot":
        path = Path(cfg_path) if cfg_path else CONFIG_PATH
        cfg  = json.loads(path.read_text(encoding="utf-8"))
        token = cfg.get("wechat_bot_token", "")
        to    = cfg.get("wechat_to_user_id", "")
        ct    = cfg.get("wechat_context_token", "")
        if not token:
            raise RuntimeError(t("bots.wechat.missing_token"))
        if not ct:
            raise RuntimeError(t("bots.wechat.missing_context"))
        return cls(token, to, ct)

    def refresh_context_token(self) -> None:
        """先拉一次 getupdates 以刷新 context_token。"""
        msgs = self._client.get_updates()
        for msg in msgs:
            ct = msg.get("context_token", "")
            if ct:
                self._context_token = ct
                _save_wechat_fields(wechat_context_token=ct)

    def push(self, text: str) -> None:
        """主动推送消息（先刷新 context_token 确保投递成功）。"""
        self.refresh_context_token()
        _send_chunks(self._client, text, self._to_user_id, self._context_token)

    def send(self, text: str) -> None:
        """直接发送（不刷新 context_token）。"""
        _send_chunks(self._client, text, self._to_user_id, self._context_token)


# ── 供 remind_check.py 调用的接口 ────────────────────────────────────────────

def send_reminder_via_wechat(title: str, subtitle: str, body: str) -> None:
    """向微信推送提醒通知（由 remind_check.py 调用）。"""
    try:
        bot = WeChatBot.from_config()
        text = f"🔔 {title}\n{subtitle}"
        if body:
            text += f"\n{body}"
        bot.push(text)
    except Exception as e:
        logger.warning(t("bots.wechat.push_error", error=e))


# ── 入口 ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description=t("bots.wechat.description"))
    parser.add_argument("--login", action="store_true", help=t("bots.wechat.login_help"))
    parser.add_argument("--test", action="store_true", help=t("bots.wechat.test_help"))
    parser.add_argument("--push", metavar="MSG", help=t("bots.wechat.push_help"))
    args = parser.parse_args()

    cfg = _load_cfg()
    token = cfg.get("wechat_bot_token", "")

    # ── 登录 ──────────────────────────────────────────────────────────────────
    if args.login or not token:
        token, account_id, user_id = do_login()
        _save_wechat_fields(
            wechat_bot_token=token,
            wechat_account_id=account_id,
            wechat_user_id=user_id,
        )
        print(t("bots.wechat.token_saved", path=CONFIG_PATH))
        print(t("bots.wechat.first_message"))
        print(t("bots.wechat.next_start"))
        # --login 模式只做扫码登录，保存完 token 后立即退出，不启动消息循环
        # 消息循环需要用户在 agent 外单独运行 python3 wechat_bot.py
        sys.exit(0)

    client = ILinkClient(token)

    # ── 测试模式 ───────────────────────────────────────────────────────────────
    if args.test:
        try:
            msgs = client.get_updates()
            print(t("bots.wechat.token_valid", count=len(msgs)))
        except Exception as e:
            print(t("bots.wechat.token_error", error=e))
            sys.exit(1)
        sys.exit(0)

    # ── 主动推送模式 ───────────────────────────────────────────────────────────
    if args.push:
        cfg = _load_cfg()
        to    = cfg.get("wechat_to_user_id", "")
        ct    = cfg.get("wechat_context_token", "")
        if not to or not ct:
            print(t("bots.wechat.missing_recipient"))
            print(t("bots.wechat.receive_first"))
            sys.exit(1)
        # 先刷新一次 context_token
        client.get_updates()
        cfg2 = _load_cfg()
        ct   = cfg2.get("wechat_context_token", ct)
        to   = cfg2.get("wechat_to_user_id", to)
        _send_chunks(client, args.push, to, ct)
        print(t("bots.sent"))
        sys.exit(0)

    # ── 正常运行：启动消息循环 ────────────────────────────────────────────────
    cfg2 = _load_cfg()
    if not cfg2.get("wechat_context_token"):
        print(t("bots.wechat.no_context_yet"))
        print(t("bots.wechat.find_bot"))
        print(t("bots.wechat.record_context"))
        print(t("bots.wechat.wait_for_first"))

    run_bot(client)


if __name__ == "__main__":
    main()
