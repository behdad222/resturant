"""Telegram bot for toggling Hiran menu item availability (`over: true/false`)."""

from __future__ import annotations

import atexit
import html
import logging
import math
import os
import sys
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from git_sync import GitSync, GitSyncError
from menu_store import Category, MenuItem, MenuStore

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("hiran.bot")

ITEMS_PER_PAGE = 12

_PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def fa_num(value: int) -> str:
    return str(value).translate(_PERSIAN_DIGITS)


def parse_admin_ids(raw: str) -> Set[int]:
    ids: Set[int] = set()
    for part in raw.replace(";", ",").split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            ids.add(int(cleaned))
        except ValueError:
            logger.warning("Ignoring invalid ADMIN_USER_IDS entry: %r", cleaned)
    return ids


class HiranMenuBot:
    def __init__(
        self,
        git_sync: GitSync,
        menu_store: MenuStore,
        admin_ids: Set[int],
    ) -> None:
        self.git_sync = git_sync
        self.menu_store = menu_store
        self.admin_ids = admin_ids

    def is_authorized(self, user_id: Optional[int]) -> bool:
        return user_id is not None and user_id in self.admin_ids

    # ------------------------------------------------------------------
    # View builders
    # ------------------------------------------------------------------

    def _build_main_view(self) -> Tuple[str, InlineKeyboardMarkup]:
        categories, items = self.menu_store.load_snapshot()
        by_cat: Dict[str, List[MenuItem]] = {}
        for item in items:
            by_cat.setdefault(item.category_id, []).append(item)

        total_items = len(items)
        total_over = sum(1 for item in items if item.over)
        total_avail = total_items - total_over

        text = (
            "🍽 <b>مدیریت موجودی منوی خانه هیران</b>\n\n"
            f"✅ موجود: <b>{fa_num(total_avail)}</b>   |   ❌ پایان سرویس: <b>{fa_num(total_over)}</b>\n\n"
            "دسته‌بندی مورد نظر را انتخاب کنید:"
        )

        rows: List[List[InlineKeyboardButton]] = []
        current_row: List[InlineKeyboardButton] = []
        for cat in categories:
            cat_items = by_cat.get(cat.category_id, [])
            if not cat_items:
                continue
            over_count = sum(1 for item in cat_items if item.over)
            label = f"{cat.title} ({fa_num(over_count)} ❌)" if over_count > 0 else cat.title
            current_row.append(
                InlineKeyboardButton(label, callback_data=f"c:{cat.category_id}:0")
            )
            if len(current_row) == 2:
                rows.append(current_row)
                current_row = []
        if current_row:
            rows.append(current_row)

        if total_over > 0:
            rows.append(
                [
                    InlineKeyboardButton(
                        f"🔴 لیست پایان سرویس‌ها ({fa_num(total_over)})",
                        callback_data="o:0",
                    )
                ]
            )
        rows.append([InlineKeyboardButton("🔄 بروزرسانی از گیت‌هاب", callback_data="r")])

        return text, InlineKeyboardMarkup(rows)

    def _build_category_view(
        self, category_id: str, page: int
    ) -> Tuple[str, InlineKeyboardMarkup]:
        categories, items = self.menu_store.load_snapshot()
        cat_map = {c.category_id: c for c in categories}
        cat = cat_map.get(category_id)
        if not cat:
            return self._build_main_view()

        cat_items = [item for item in items if item.category_id == category_id]
        total_pages = max(1, math.ceil(len(cat_items) / ITEMS_PER_PAGE))
        page = max(0, min(page, total_pages - 1))
        page_items = cat_items[page * ITEMS_PER_PAGE : (page + 1) * ITEMS_PER_PAGE]

        over_count = sum(1 for item in cat_items if item.over)
        avail_count = len(cat_items) - over_count

        text = (
            f"📂 <b>دسته: {html.escape(cat.title)}</b>\n"
            f"✅ موجود: <b>{fa_num(avail_count)}</b>   |   ❌ پایان سرویس: <b>{fa_num(over_count)}</b>\n\n"
            "روی هر آیتم بزنید تا وضعیت سرویس‌دهی آن تغییر کند:"
        )

        rows: List[List[InlineKeyboardButton]] = []
        for item in page_items:
            if item.over:
                label = f"❌ {item.name_fa} — پایان سرویس"
                desired = "0"
            else:
                label = f"✅ {item.name_fa}"
                desired = "1"
            rows.append(
                [
                    InlineKeyboardButton(
                        label,
                        callback_data=f"t:{item.item_id}:{desired}:c:{page}",
                    )
                ]
            )

        if total_pages > 1:
            nav_row: List[InlineKeyboardButton] = []
            if page > 0:
                nav_row.append(
                    InlineKeyboardButton("◀️ قبلی", callback_data=f"c:{category_id}:{page - 1}")
                )
            nav_row.append(
                InlineKeyboardButton(
                    f"صفحه {fa_num(page + 1)} از {fa_num(total_pages)}",
                    callback_data="noop",
                )
            )
            if page < total_pages - 1:
                nav_row.append(
                    InlineKeyboardButton("بعدی ▶️", callback_data=f"c:{category_id}:{page + 1}")
                )
            rows.append(nav_row)

        rows.append([InlineKeyboardButton("🔙 بازگشت به دسته‌بندی‌ها", callback_data="m")])
        return text, InlineKeyboardMarkup(rows)

    def _build_over_list_view(self, page: int) -> Tuple[str, InlineKeyboardMarkup]:
        categories, items = self.menu_store.load_snapshot()
        cat_titles = {c.category_id: c.title for c in categories}
        cat_order = {c.category_id: idx for idx, c in enumerate(categories)}

        over_items = [item for item in items if item.over]
        over_items.sort(key=lambda i: (cat_order.get(i.category_id, 999), i.weight, i.name_fa))

        if not over_items:
            text = (
                "🎉 <b>همه آیتم‌های منو در حال حاضر موجود هستند!</b>\n\n"
                "هیچ آیتمی در وضعیت «پایان سرویس» نیست."
            )
            markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔙 بازگشت به دسته‌بندی‌ها", callback_data="m")]]
            )
            return text, markup

        total_pages = max(1, math.ceil(len(over_items) / ITEMS_PER_PAGE))
        page = max(0, min(page, total_pages - 1))
        page_items = over_items[page * ITEMS_PER_PAGE : (page + 1) * ITEMS_PER_PAGE]

        text = (
            f"🔴 <b>آیتم‌های پایان سرویس ({fa_num(len(over_items))} مورد)</b>\n\n"
            "روی هر آیتم بزنید تا دوباره <b>موجود</b> شود:"
        )

        rows: List[List[InlineKeyboardButton]] = []
        for item in page_items:
            cat_title = cat_titles.get(item.category_id, item.category_id)
            label = f"❌ {item.name_fa} ({cat_title})"
            rows.append(
                [
                    InlineKeyboardButton(
                        label,
                        callback_data=f"t:{item.item_id}:0:o:{page}",
                    )
                ]
            )

        if total_pages > 1:
            nav_row: List[InlineKeyboardButton] = []
            if page > 0:
                nav_row.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"o:{page - 1}"))
            nav_row.append(
                InlineKeyboardButton(
                    f"صفحه {fa_num(page + 1)} از {fa_num(total_pages)}",
                    callback_data="noop",
                )
            )
            if page < total_pages - 1:
                nav_row.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"o:{page + 1}"))
            rows.append(nav_row)

        rows.append([InlineKeyboardButton("🔙 بازگشت به دسته‌بندی‌ها", callback_data="m")])
        return text, InlineKeyboardMarkup(rows)

    # ------------------------------------------------------------------
    # Handlers
    # ------------------------------------------------------------------

    async def cmd_myid(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not user or not update.message:
            return
        await update.message.reply_text(
            f"🆔 آیدی عددی تلگرام شما:\n<code>{user.id}</code>",
            parse_mode="HTML",
        )

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if not update.message:
            return
        if not self.is_authorized(user.id if user else None):
            uid = user.id if user else "نامشخص"
            await update.message.reply_text(
                "⛔ شما دسترسی مدیریت منو را ندارید.\n"
                f"🆔 آیدی عددی شما: <code>{uid}</code>\n"
                "در صورت نیاز، این عدد را در <code>ADMIN_USER_IDS</code> تنظیمات ربات اضافه کنید.",
                parse_mode="HTML",
            )
            return

        status_msg = await update.message.reply_text("⏳ در حال دریافت آخرین وضعیت منو از گیت‌هاب...")
        try:
            await self.git_sync.sync()
        except GitSyncError as exc:
            logger.error("Initial sync failed: %s", exc)
            await status_msg.edit_text(
                "⚠️ خطا در همگام‌سازی با گیت‌هاب:\n"
                f"<code>{html.escape(str(exc))}</code>",
                parse_mode="HTML",
            )
            return

        text, markup = self._build_main_view()
        await status_msg.edit_text(text, reply_markup=markup, parse_mode="HTML")

    async def _safe_edit(
        self, query, text: str, markup: InlineKeyboardMarkup
    ) -> None:
        try:
            await query.edit_message_text(
                text=text,
                reply_markup=markup,
                parse_mode="HTML",
            )
        except BadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                raise

    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if not query:
            return

        user = update.effective_user
        if not self.is_authorized(user.id if user else None):
            await query.answer("⛔ شما دسترسی مدیریت منو را ندارید.", show_alert=True)
            return

        data = query.data or ""
        if data == "noop":
            await query.answer()
            return

        if data == "m":
            await query.answer()
            text, markup = self._build_main_view()
            await self._safe_edit(query, text, markup)
            return

        if data == "r":
            try:
                await self.git_sync.sync()
            except GitSyncError as exc:
                logger.error("Refresh sync failed: %s", exc)
                await query.answer(f"⚠️ خطا در بروزرسانی:\n{exc}", show_alert=True)
                return
            await query.answer("✅ منو از گیت‌هاب بروزرسانی شد.")
            text, markup = self._build_main_view()
            await self._safe_edit(query, text, markup)
            return

        if data.startswith("c:"):
            parts = data.split(":")
            if len(parts) != 3:
                await query.answer("دستور نامعتبر است.")
                return
            category_id = parts[1]
            page = int(parts[2]) if parts[2].isdigit() else 0
            await query.answer()
            text, markup = self._build_category_view(category_id, page)
            await self._safe_edit(query, text, markup)
            return

        if data.startswith("o:"):
            parts = data.split(":")
            page = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
            await query.answer()
            text, markup = self._build_over_list_view(page)
            await self._safe_edit(query, text, markup)
            return

        if data.startswith("t:"):
            await self._handle_toggle(query, data, user)
            return

        await query.answer("دستور ناشناخته است.")

    async def _handle_toggle(self, query, data: str, user) -> None:
        parts = data.split(":")
        if len(parts) != 5:
            await query.answer("دستور نامعتبر است.")
            return

        _, item_id, desired_str, src, page_str = parts
        desired_over = desired_str == "1"
        page = int(page_str) if page_str.isdigit() else 0

        toggled_item: Dict[str, Optional[MenuItem]] = {"item": None}

        def apply_change() -> Tuple[bool, List[str], str]:
            item = self.menu_store.find_item_by_id(item_id)
            if not item:
                return False, [], ""
            toggled_item["item"] = item
            changed = self.menu_store.set_item_over(item.filename, desired_over)
            if not changed:
                return False, [], ""
            status_en = "over" if desired_over else "available"
            who = user.username or str(user.id)
            commit_msg = f"menu: set {item.name_fa} ({item.filename}) -> {status_en} via telegram (@{who})"
            return True, [item.rel_path], commit_msg

        try:
            pushed = await self.git_sync.apply_and_push(apply_change)
        except GitSyncError as exc:
            logger.error("Toggle push failed: %s", exc)
            await query.answer(
                f"❌ خطا در ثبت تغییر روی گیت‌هاب:\n{str(exc)[:160]}",
                show_alert=True,
            )
            return
        except Exception as exc:
            logger.exception("Unexpected error during toggle")
            await query.answer(f"❌ خطای غیرمنتظره:\n{str(exc)[:160]}", show_alert=True)
            return

        item = toggled_item["item"]
        if item is None:
            await query.answer("⚠️ این آیتم دیگر در منو پیدا نشد.", show_alert=True)
            text, markup = self._build_main_view()
            await self._safe_edit(query, text, markup)
            return

        if pushed:
            if desired_over:
                toast = f"❌ «{item.name_fa}» پایان سرویس شد — تا لحظاتی دیگر روی سایت اعمال می‌شود"
            else:
                toast = f"✅ «{item.name_fa}» موجود شد — تا لحظاتی دیگر روی سایت اعمال می‌شود"
        else:
            toast = f"ℹ️ «{item.name_fa}» از قبل در همین وضعیت بود"

        await query.answer(toast)

        if src == "o":
            text, markup = self._build_over_list_view(page)
        else:
            text, markup = self._build_category_view(item.category_id, page)
        await self._safe_edit(query, text, markup)


def load_config() -> dict:
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.is_file():
        load_dotenv(env_path)
    else:
        load_dotenv()

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        logger.error("TELEGRAM_BOT_TOKEN is required. Copy .env.example to .env and fill it in.")
        sys.exit(1)

    repo_url = os.getenv("GITHUB_REPO_URL", "https://github.com/behdad222/resturant.git").strip()
    branch = os.getenv("GITHUB_BRANCH", "main").strip() or "main"
    github_token = os.getenv("GITHUB_TOKEN", "").strip() or None
    ssh_key_path = os.getenv("GIT_SSH_KEY_PATH", "").strip() or None
    default_repo_dir = Path(__file__).resolve().parent / "data" / "repo"
    repo_dir = Path(os.getenv("REPO_DIR", str(default_repo_dir))).expanduser().resolve()
    menu_rel_dir = os.getenv("MENU_REL_DIR", "content/fa/menu").strip()
    admin_ids = parse_admin_ids(os.getenv("ADMIN_USER_IDS", ""))
    author_name = os.getenv("GIT_AUTHOR_NAME", "Hiran Menu Bot").strip() or "Hiran Menu Bot"
    author_email = os.getenv("GIT_AUTHOR_EMAIL", "bot@hiranhouse.com").strip() or "bot@hiranhouse.com"

    if not admin_ids:
        logger.warning(
            "ADMIN_USER_IDS is empty! Nobody will be able to edit the menu until you add at least one Telegram user ID. "
            "Send /myid to the bot to discover your user ID."
        )

    return {
        "bot_token": bot_token,
        "repo_url": repo_url,
        "branch": branch,
        "github_token": github_token,
        "ssh_key_path": ssh_key_path,
        "repo_dir": repo_dir,
        "menu_rel_dir": menu_rel_dir,
        "admin_ids": admin_ids,
        "author_name": author_name,
        "author_email": author_email,
    }


def main() -> None:
    cfg = load_config()

    git_sync = GitSync(
        repo_dir=cfg["repo_dir"],
        repo_url=cfg["repo_url"],
        branch=cfg["branch"],
        github_token=cfg["github_token"],
        ssh_key_path=cfg["ssh_key_path"],
        author_name=cfg["author_name"],
        author_email=cfg["author_email"],
    )
    atexit.register(git_sync.cleanup)

    menu_store = MenuStore(repo_dir=cfg["repo_dir"], menu_rel_dir=cfg["menu_rel_dir"])
    bot = HiranMenuBot(git_sync=git_sync, menu_store=menu_store, admin_ids=cfg["admin_ids"])

    async def post_init(app: Application) -> None:
        logger.info("Initializing local git checkout at %s ...", cfg["repo_dir"])
        await git_sync.ensure_ready()
        cats, items = menu_store.load_snapshot()
        logger.info("Loaded %d categories and %d active menu items.", len(cats), len(items))

    application = Application.builder().token(cfg["bot_token"]).post_init(post_init).build()
    application.add_handler(CommandHandler(["start", "menu"], bot.cmd_start))
    application.add_handler(CommandHandler("myid", bot.cmd_myid))
    application.add_handler(CallbackQueryHandler(bot.on_callback))

    logger.info("Starting Hiran Menu Telegram Bot (polling)...")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
