# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 경매장 시스템 (등록/목록/구매/내 거래/만료 처리).

원본 fishing9.py에서는 이 내용이 `button_handler_part6`의 경매 섹션과
`button_handler_part7` 두 곳에 나뉘어 있었다. `button_handler`(파트 5)는
처리하지 못한 콜백을 `button_handler_part6`에 넘기고, `button_handler_part6`는
끝까지 가면 `return False`로 "다음 핸들러에게 넘긴다"는 의도였지만, 그
반환값을 받아 `button_handler_part7`을 호출하는 코드가 어디에도 없었다
(grep으로 확인). 그 결과 경매장 등록/목록/내 거래 콜백 중 상당수가
실제로는 텔레그램에서 절대 응답하지 않는 죽은 코드였다.

이 파일은 fishing_callbacks.button_handler가 처리하지 못한 모든 콜백의
마지막 위임 대상인 `handle_auction_callback(update, context, command)`을
제공해서 그 끊어진 연결을 실제로 완성한다. (해시 prefix 파싱/소유자
검증은 fishing_callbacks.button_handler가 이미 한 번 수행하므로 여기서는
디코딩된 `command` 문자열만 받는다.)

원본 button_handler_part6 안에는 같은 명령어를 처리하는 if-블록이 여러 번
반복돼 있었고(AI 보조 패치가 누적되며 생긴 잔재), Python의 순차 if-체인
특성상 항상 "먼저 나오는" 블록만 실행되고 그 뒤에 다시 등장하는 블록은
죽은 코드였다. 단순히 먼저 나온 걸 베끼지 않고, 실제로 더 완전한 버전을
기준으로 다시 정리했다:

- `auction_register`: 초신성 펫을 등록 대상에서 제외하는 버전(나중에 다시
  나온 버전)이 더 완전해서 그걸 기준으로 썼다.
- 경매 구매 확인 화면: "auction_select_{id}" → 즉시 "auction_buy_{id}"
  버튼만 보여주는 단순한 버전이 먼저 나오고, 그 뒤에 판매자 정보/잔액
  부족 체크/취소 버튼까지 갖춘 더 완전한 버전("auction_buy_confirm_{id}")이
  다시 나오는데 if-체인 순서상 항상 앞 버전만 실행됐다. 더 완전한 뒤
  버전을 기준으로 합쳤다.
- `auction_select_pet_`/`auction_select_title_` (펫/칭호를 등록가 입력
  단계로 넘기는 콜백)은 원본에서 범용 `auction_select_` 체크보다 *뒤에*
  있어서, 등록용 펫/칭호를 고르면 항상 "잘못된 경매 ID입니다" 오류만
  뜨고 가격 입력 단계로 절대 못 넘어가는 버그가 있었다(둘 다
  "auction_select_"로 시작해서 범용 체크가 먼저 가로챔). 여기서는 구체적인
  prefix 체크를 범용 체크보다 먼저 두어 고쳤다.
- `auction_item_info_`(button_handler_part7에 있던 상세보기 핸들러)는
  그 콜백 데이터를 만들어 보내는 버튼이 코드 전체에 단 하나도 없어서
  100% 죽은 코드였다. 새 UI를 추가하는 대신 그냥 제외했다.
- `cleanup_expired_auctions`/`send_auction_notifications`는 원본에서
  만료 아이템 반환 + DB 삭제 SQL을 매번 똑같이 복붙해서 갖고 있었는데,
  이미 fishing_database.py에 있는 `remove_expired_auctions()`가 똑같은
  일을 하므로 그걸 재사용한다.

`pending_auction_pet_selection`/`pending_auction_title_selection`/
`pending_auction_registration`/`auction_items`(딕셔너리)/`auction_counter`
전역 변수는 선언만 되고 실제로는 어디서도 읽거나 쓰이지 않는 죽은 상태라
fishing_state.py에서 제거했다. 경매 가격 입력 대기 상태는
`pending_auction_price_input` 하나만 실제로 쓰인다.
"""

import datetime
import json
import math

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import fishing_auth as auth
import fishing_database as database
import fishing_state as state
import fishing_utils as utils


def build_auction_items_page(items: list, page: int, category: str, uid: int) -> tuple:
    """경매 아이템 목록 페이지"""
    try:
        items_per_page = 5
        total_pages = max(1, math.ceil(len(items) / items_per_page)) if items else 1
        page = max(1, min(page, total_pages))

        start = (page - 1) * items_per_page
        end = start + items_per_page
        page_items = items[start:end] if items else []

        category_names = {"pet": "펫", "title": "칭호"}
        category_name = category_names.get(category, category)

        text = f"<b>📋 {category_name} 경매 목록</b>\n페이지 {page}/{total_pages}\n━━━━━━━━━━━━━━━━━━━━━━━━━\n"

        if not page_items:
            text += "등록된 아이템이 없습니다."
            kb = [[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "auction_list"))]]
            return text, InlineKeyboardMarkup(kb)

        for i, item in enumerate(page_items, start=1):
            if isinstance(item, dict):
                item_data = item.get("item_data", {})
                if category == "pet" and isinstance(item_data, dict):
                    pet_rarity = item_data.get("rarity", "일반")
                    pet_name = item_data.get("name", "이름없음")
                    pet_level = item_data.get("level", 1)
                    item_name = f"[{pet_rarity}] {pet_name} (Lv.{pet_level})"
                elif category == "title" and isinstance(item_data, dict):
                    item_name = item_data.get("title", "알 수 없는 칭호")
                else:
                    item_name = "알 수 없는 아이템"

                price = item.get('price', 0)
                text += f"{i}. {item_name}\n   💰 {price:,}골드\n\n"

        kb = []
        number_buttons = []
        for i in range(1, len(page_items) + 1):
            auction_id = page_items[i - 1].get("id", 0)
            number_buttons.append(
                InlineKeyboardButton(str(i), callback_data=utils.prefix_callback(uid, f"auction_select_{auction_id}"))
            )

        if number_buttons:
            kb.append(number_buttons)

        nav_buttons = []
        if page > 1:
            nav_buttons.append(InlineKeyboardButton("◀ 이전", callback_data=utils.prefix_callback(uid, f"auction_list_{category}_page_{page-1}")))
        if page < total_pages:
            nav_buttons.append(InlineKeyboardButton("다음 ▶", callback_data=utils.prefix_callback(uid, f"auction_list_{category}_page_{page+1}")))

        if nav_buttons:
            kb.append(nav_buttons)

        kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "auction_list"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"경매 아이템 페이지 생성 오류: {e}")
        return "❗ 경매 목록 로드 오류", InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "auction_list"))]])


def build_pet_selection_for_auction(user: dict, page: int = 1) -> tuple:
    """경매장 등록용 펫 선택 페이지"""
    try:
        pets = user.get("pets_owned", [])

        # 초신성 펫은 등록 불가 (너무 귀해서)
        sellable_pets = [pet for pet in pets if isinstance(pet, dict) and pet.get("rarity") != "초신성"]

        if not sellable_pets:
            return "❗ 등록할 수 있는 펫이 없습니다.\n(초신성 펫은 등록할 수 없습니다)", None

        items_per_page = 5
        total_pages = max(1, math.ceil(len(sellable_pets) / items_per_page))
        page = max(1, min(page, total_pages))

        start = (page - 1) * items_per_page
        end = start + items_per_page
        page_pets = sellable_pets[start:end]

        text = f"<b>🐾 등록할 펫 선택</b>\n페이지 {page}/{total_pages}\n━━━━━━━━━━━━━━━━━\n"

        kb = []
        for i, pet in enumerate(page_pets):
            if isinstance(pet, dict):
                global_index = start + i
                pet_name = pet.get("name", "이름없음")
                pet_rarity = pet.get("rarity", "일반")
                pet_level = pet.get("level", 1)
                label = f"[{pet_rarity}] {pet_name} (Lv.{pet_level})"
                kb.append([InlineKeyboardButton(label, callback_data=utils.prefix_callback(user["id"], f"auction_select_pet_{global_index}"))])

        nav_buttons = []
        if page > 1:
            nav_buttons.append(InlineKeyboardButton("◀ 이전", callback_data=utils.prefix_callback(user["id"], f"auction_pet_page_{page-1}")))
        if page < total_pages:
            nav_buttons.append(InlineKeyboardButton("다음 ▶", callback_data=utils.prefix_callback(user["id"], f"auction_pet_page_{page+1}")))

        if nav_buttons:
            kb.append(nav_buttons)

        kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_register"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"펫 선택 페이지 생성 오류: {e}")
        return "❗ 펫 목록 로드 오류", None


def build_title_selection_for_auction(user: dict) -> tuple:
    """경매장 등록용 칭호 선택"""
    try:
        custom_titles = user.get("custom_titles", set())
        if isinstance(custom_titles, list):
            titles = custom_titles
        elif isinstance(custom_titles, set):
            titles = list(custom_titles)
        else:
            titles = []

        if not titles:
            return "❗ 등록할 수 있는 칭호가 없습니다.", None

        text = "<b>🎖️ 등록할 칭호 선택</b>\n━━━━━━━━━━━━━━━━━\n"

        kb = []
        for i, title in enumerate(titles):
            kb.append([InlineKeyboardButton(title, callback_data=utils.prefix_callback(user["id"], f"auction_select_title_{i}"))])

        kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_register"))])

        return text, InlineKeyboardMarkup(kb)
    except Exception as e:
        print(f"칭호 선택 페이지 생성 오류: {e}")
        return "❗ 칭호 목록 로드 오류", None


def build_auction_my_trades_menu(user_id: int) -> tuple:
    """내 거래 메뉴 생성"""
    text = "<b>📊 내 거래 내역</b>\n확인할 내역을 선택하세요."

    kb = [
        [InlineKeyboardButton("📤 판매 내역", callback_data=utils.prefix_callback(user_id, "auction_my_sales"))],
        [InlineKeyboardButton("📥 구매 내역", callback_data=utils.prefix_callback(user_id, "auction_my_purchases"))],
        [InlineKeyboardButton("🔄 현재 등록", callback_data=utils.prefix_callback(user_id, "auction_my_current"))],
        [InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user_id, "auction_main"))]
    ]

    return text, InlineKeyboardMarkup(kb)


def build_trade_history_display(trades: list, trade_type: str) -> str:
    """거래 내역 표시 함수"""
    title = "🔄 현재 등록"
    try:
        if trade_type == "sales":
            title = "📤 판매 내역"
        elif trade_type == "purchases":
            title = "📥 구매 내역"
        else:
            title = "🔄 현재 등록"

        text = f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━\n"

        if not trades:
            text += "거래 내역이 없습니다."
            return text

        for i, trade in enumerate(trades[:10], 1):
            if not isinstance(trade, dict):
                continue

            item_data = trade.get("item_data", {})
            if trade.get("item_type") == "pet":
                item_name = f"[{item_data.get('rarity', '일반')}] {item_data.get('name', '이름없음')} (Lv.{item_data.get('level', 1)})"
            else:
                item_name = f"칭호: {item_data.get('title', '이름없음')}"

            if trade_type == "current":
                expires_at_str = trade.get("expires_at", "")
                try:
                    expires_at = datetime.datetime.fromisoformat(expires_at_str)
                    remaining = expires_at - datetime.datetime.now()
                    hours_left = max(0, int(remaining.total_seconds() / 3600))
                except (ValueError, TypeError):
                    hours_left = 0
                text += f"{i}. {item_name}\n   💰 {trade.get('price', 0):,}골드 | ⏰ {hours_left}시간 남음\n\n"
            else:
                date = trade.get("created_at", "")[:10] if trade.get("created_at") else "날짜 없음"
                text += f"{i}. {item_name}\n   💰 {trade.get('price', 0):,}골드 | 📅 {date}\n\n"

        return text
    except Exception as e:
        print(f"거래 내역 표시 오류: {e}")
        return f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━\n❗ 데이터 로드 오류"


async def handle_auction_price_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """경매 가격 입력 처리 (펫/칭호 등록의 마지막 단계)"""
    user_id = update.effective_user.id

    if user_id not in state.pending_auction_price_input:
        return False

    try:
        price_text = update.message.text.strip()
        price = int(price_text)
        if price <= 0:
            raise ValueError()
    except (ValueError, TypeError):
        await update.message.reply_text("⚠️ 올바른 가격을 입력해주세요. (양수만 가능)")
        return True

    auction_data = state.pending_auction_price_input.pop(user_id)
    item_type = auction_data["type"]
    item_data = auction_data["data"]

    # 사용자의 등록 제한 확인 (최대 3개)
    user = database.get_user(user_id)
    user_auctions = [item for item in database.get_auction_items() if item.get("seller_id") == user_id]

    if len(user_auctions) >= 3:
        await update.message.reply_text("❗ 최대 3개까지만 등록할 수 있습니다. 기존 등록 물품을 먼저 정리해주세요.")
        return True

    # 아이템을 사용자에게서 제거
    if item_type == "pet":
        pets = user.get("pets_owned", [])
        for i, pet in enumerate(pets):
            if (isinstance(pet, dict) and isinstance(item_data, dict) and
                pet.get("name") == item_data.get("name") and
                pet.get("rarity") == item_data.get("rarity") and
                pet.get("level") == item_data.get("level")):
                user["pets_owned"].pop(i)
                break
        item_name = f"[{item_data.get('rarity', '일반')}] {item_data.get('name', '이름없음')} (Lv.{item_data.get('level', 1)})"
    else:  # title
        title_name = item_data.get("title", "")
        custom_titles = user.get("custom_titles", set())
        if isinstance(custom_titles, set) and title_name in custom_titles:
            custom_titles.discard(title_name)
        elif isinstance(custom_titles, list) and title_name in custom_titles:
            custom_titles.remove(title_name)
        item_name = f"칭호: {title_name}"

    # 경매 등록
    auction_id = database.save_auction_item(user_id, item_type, item_data, price)

    if auction_id:
        database.save_user(user_id)
        success_msg = (
            f"✅ 경매 등록 완료!\n"
            f"📦 아이템: {item_name}\n"
            f"💰 판매가: {price:,}골드\n"
            f"⏰ 24시간 후 자동 삭제됩니다."
        )
        await update.message.reply_text(success_msg)
    else:
        await update.message.reply_text("❗ 등록 중 오류가 발생했습니다.")

    return True


async def auction_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """경매장 관련 메시지 처리 (가격 입력 대기 중인 사용자의 메시지를 가로챔)"""
    if await auth.check_maintenance(update, context):
        return False

    user_id = update.effective_user.id

    if user_id in state.pending_auction_price_input:
        return await handle_auction_price_input(update, context)

    return False


def cleanup_expired_auctions() -> int:
    """만료된 경매 정리 (주기적 실행용) - 반환된 아이템 개수만 알면 되는 호출부용"""
    try:
        return len(database.remove_expired_auctions())
    except Exception as e:
        print(f"❌ 만료 경매 정리 오류: {e}")
        return 0


async def send_auction_notifications(context: ContextTypes.DEFAULT_TYPE):
    """만료된 경매 아이템을 정리하고 판매자에게 알림을 발송 (주기적 실행)"""
    try:
        print("🔄 경매 만료 처리 시작...")
        expired_items = database.remove_expired_auctions()

        if not expired_items:
            print("✅ 만료된 경매 아이템 없음")
            return

        print(f"📦 처리할 만료 아이템: {len(expired_items)}개")

        for seller_id, item_type, item_data_str, price in expired_items:
            try:
                item_data = json.loads(item_data_str)
                if item_type == "pet":
                    item_name = f"[{item_data.get('rarity', '일반')}] {item_data.get('name', '이름없음')} (Lv.{item_data.get('level', 1)})"
                else:
                    item_name = f"칭호: {item_data.get('title', '이름없음')}"

                msg = (
                    f"⏰ <b>경매 기간 만료</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 아이템: {item_name}\n"
                    f"💰 등록가: {price:,}골드\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"✅ 아이템이 인벤토리로 반환되었습니다."
                )

                await context.bot.send_message(chat_id=seller_id, text=msg, parse_mode="HTML")
                print(f"✅ 만료 처리 완료: 사용자 {seller_id}, {item_name}")
            except Exception as e:
                print(f"❌ 만료 처리 알림 실패: 사용자 {seller_id} - {e}")
                continue

        print(f"✅ 경매 만료 처리 완료: {len(expired_items)}개 아이템 처리")
    except Exception as e:
        print(f"❌ 경매 만료 처리 오류: {e}")


async def handle_auction_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, command: str) -> bool:
    """경매장 콜백 처리 (소유자 검증/해시 복원은 fishing_callbacks.button_handler가 이미 수행함)"""
    query = update.callback_query
    try:
        if command == "auction_main":
            user = database.get_user(query.from_user.id)
            uid = user["id"]

            text = (
                "<b>🏪 경매장</b>\n"
                "플레이어 간 아이템 거래를 할 수 있습니다.\n"
                "━━━━━━━━━━━━━━━━━\n"
                "아래에서 원하는 메뉴를 선택하세요."
            )

            kb = [
                [InlineKeyboardButton("📦 등록하기", callback_data=utils.prefix_callback(uid, "auction_register"))],
                [
                    InlineKeyboardButton("📋 목록보기", callback_data=utils.prefix_callback(uid, "auction_list")),
                    InlineKeyboardButton("📊 내 거래", callback_data=utils.prefix_callback(uid, "auction_my_trades"))
                ]
            ]

            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command == "auction_register":
            # 경매 등록은 개인 DM에서만 가능
            if update.effective_chat.type != "private":
                await query.answer("❗ 경매 등록은 봇과의 개인 대화에서만 가능합니다.", show_alert=True)
                return True

            user = database.get_user(query.from_user.id)
            uid = user["id"]

            pets = user.get("pets_owned", [])
            custom_titles = user.get("custom_titles", set())

            # 초신성이 아닌 펫만 등록 가능
            sellable_pets = [pet for pet in pets if isinstance(pet, dict) and pet.get("rarity") != "초신성"]

            if isinstance(custom_titles, set):
                titles = list(custom_titles)
            elif isinstance(custom_titles, list):
                titles = custom_titles
            else:
                titles = []

            if not sellable_pets and not titles:
                await query.edit_message_text("❗ 등록할 수 있는 아이템이 없습니다.\n(펫 또는 관리자가 지급한 칭호만 등록 가능)\n(초신성 펫은 등록 불가)")
                return True

            text = "<b>📦 경매 등록</b>\n등록할 아이템 종류를 선택하세요."
            kb = []

            if sellable_pets:
                kb.append([InlineKeyboardButton("🐾 펫", callback_data=utils.prefix_callback(uid, "auction_register_pet"))])
            if titles:
                kb.append([InlineKeyboardButton("🎖️ 칭호", callback_data=utils.prefix_callback(uid, "auction_register_title"))])

            kb.append([InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "auction_main"))])

            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command == "auction_register_pet":
            user = database.get_user(query.from_user.id)
            text, markup = build_pet_selection_for_auction(user, 1)
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return True

        if command == "auction_register_title":
            user = database.get_user(query.from_user.id)
            text, markup = build_title_selection_for_auction(user)
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return True

        if command.startswith("auction_pet_page_"):
            user = database.get_user(query.from_user.id)
            try:
                page = int(command.split("_")[-1])
            except (ValueError, IndexError):
                await query.answer("페이지 정보 오류", show_alert=True)
                return True
            text, markup = build_pet_selection_for_auction(user, page)
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return True

        # 펫/칭호를 등록가 입력 단계로 넘기는 콜백은 둘 다 "auction_select_"로
        # 시작하므로, 아래의 범용 "auction_select_" (구매 확인) 체크보다
        # 반드시 먼저 와야 한다 (원본의 순서 버그 수정).
        if command.startswith("auction_select_pet_"):
            user = database.get_user(query.from_user.id)
            try:
                pet_index = int(command.replace("auction_select_pet_", ""))
            except (ValueError, IndexError):
                await query.answer("❗ 잘못된 펫 번호입니다.", show_alert=True)
                return True

            pets = user.get("pets_owned", [])
            sellable_pets = [pet for pet in pets if isinstance(pet, dict) and pet.get("rarity") != "초신성"]

            if pet_index < 0 or pet_index >= len(sellable_pets):
                await query.answer("잘못된 펫 번호입니다.", show_alert=True)
                return True

            selected_pet = sellable_pets[pet_index]

            state.pending_auction_price_input[user["id"]] = {
                "type": "pet",
                "data": selected_pet
            }

            pet_name = selected_pet.get("name", "이름없음")
            pet_rarity = selected_pet.get("rarity", "일반")
            pet_level = selected_pet.get("level", 1)
            display_name = f"[{pet_rarity}] {pet_name} (Lv.{pet_level})"

            await query.edit_message_text(
                f"✅ 선택된 펫: {display_name}\n\n"
                f"💰 판매하고 싶은 가격을 입력해주세요.\n"
                f"(단위: 골드, 숫자만 입력)"
            )
            return True

        if command.startswith("auction_select_title_"):
            user = database.get_user(query.from_user.id)
            try:
                title_index = int(command.replace("auction_select_title_", ""))
            except (ValueError, IndexError):
                await query.answer("❗ 잘못된 칭호 번호입니다.", show_alert=True)
                return True

            custom_titles = user.get("custom_titles", set())
            if isinstance(custom_titles, set):
                titles = list(custom_titles)
            elif isinstance(custom_titles, list):
                titles = custom_titles
            else:
                titles = []

            if title_index < 0 or title_index >= len(titles):
                await query.answer("잘못된 칭호 번호입니다.", show_alert=True)
                return True

            selected_title = titles[title_index]

            state.pending_auction_price_input[user["id"]] = {
                "type": "title",
                "data": {"title": selected_title}
            }

            await query.edit_message_text(
                f"✅ 선택된 칭호: {selected_title}\n\n"
                f"💰 판매하고 싶은 가격을 입력해주세요.\n"
                f"(단위: 골드, 숫자만 입력)"
            )
            return True

        if command == "auction_list":
            user = database.get_user(query.from_user.id)
            uid = user["id"]

            text = "<b>📋 경매장 목록</b>\n카테고리를 선택하세요."

            kb = [
                [InlineKeyboardButton("🐾 펫", callback_data=utils.prefix_callback(uid, "auction_list_pet"))],
                [InlineKeyboardButton("🎖️ 칭호", callback_data=utils.prefix_callback(uid, "auction_list_title"))],
                [InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(uid, "auction_main"))]
            ]

            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command.startswith("auction_list_"):
            user = database.get_user(query.from_user.id)
            uid = user["id"]

            if command == "auction_list_pet":
                items = database.get_auction_items("pet")
                text, markup = build_auction_items_page(items, 1, "pet", uid)
            elif command == "auction_list_title":
                items = database.get_auction_items("title")
                text, markup = build_auction_items_page(items, 1, "title", uid)
            else:
                # 페이지네이션: auction_list_pet_page_2 형태
                parts = command.split("_")
                if len(parts) >= 5 and parts[3] == "page":
                    category = parts[2]
                    try:
                        page = int(parts[4])
                    except (ValueError, IndexError):
                        page = 1
                    items = database.get_auction_items(category)
                    text, markup = build_auction_items_page(items, page, category, uid)
                else:
                    await query.answer("❗ 잘못된 요청입니다.", show_alert=True)
                    return True

            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return True

        # 구매 확인 화면 (목록에서 숫자 버튼 클릭 -> 경매 ID 그대로 들어옴)
        if command.startswith("auction_select_"):
            try:
                auction_id = int(command.replace("auction_select_", ""))
            except (ValueError, IndexError):
                await query.answer("❗ 잘못된 경매 ID입니다.", show_alert=True)
                return True

            all_items = database.get_auction_items()
            selected_item = None
            for item in all_items:
                if item.get("id") == auction_id:
                    selected_item = item
                    break

            if not selected_item:
                await query.answer("❗ 해당 경매 아이템을 찾을 수 없습니다.", show_alert=True)
                return True

            user = database.get_user(query.from_user.id)
            item_data = selected_item.get("item_data", {})

            if selected_item.get("item_type") == "pet":
                item_name = f"[{item_data.get('rarity', '일반')}] {item_data.get('name', '이름없음')} (Lv.{item_data.get('level', 1)})"
                detail_info = (
                    f"공격력: {item_data.get('attack', 5)}\n"
                    f"체력: {item_data.get('hp', 5)}\n"
                    f"민첩성: {item_data.get('agility', 5)}"
                )
            else:
                item_name = f"칭호: {item_data.get('title', '이름없음')}"
                detail_info = "특별한 칭호입니다."

            try:
                seller = database.get_user(selected_item.get("seller_id"))
                seller_name = seller.get("tag", "알 수 없음")
            except Exception:
                seller_name = "알 수 없음"

            price = selected_item.get('price', 0)
            user_coin = user.get('coin', 0)

            confirm_text = (
                f"<b>💰 구매 확인</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📦 아이템: {item_name}\n"
                f"📊 상세정보:\n{detail_info}\n"
                f"👤 판매자: {seller_name}\n"
                f"💰 가격: {price:,}골드\n"
                f"💳 내 잔고: {user_coin:,}골드\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            )

            if user_coin < price:
                confirm_text += "❌ 골드가 부족합니다!"
                kb = [[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_list"))]]
            else:
                confirm_text += "구매하시겠습니까?"
                kb = [
                    [
                        InlineKeyboardButton("✅ 구매하기", callback_data=utils.prefix_callback(user["id"], f"auction_buy_confirm_{auction_id}")),
                        InlineKeyboardButton("❌ 취소", callback_data=utils.prefix_callback(user["id"], "auction_list"))
                    ]
                ]

            await query.edit_message_text(confirm_text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command.startswith("auction_buy_confirm_"):
            try:
                auction_id = int(command.replace("auction_buy_confirm_", ""))
            except (ValueError, IndexError):
                await query.answer("❗ 잘못된 경매 ID입니다.", show_alert=True)
                return True

            user = database.get_user(query.from_user.id)
            success, result = database.buy_auction_item(auction_id, user["id"])

            if success:
                item_data = result["item_data"]
                if "name" in item_data:  # 펫
                    item_name = f"[{item_data['rarity']}] {item_data['name']} (Lv.{item_data['level']})"
                else:  # 칭호
                    item_name = f"칭호: {item_data['title']}"

                success_msg = (
                    f"✅ <b>구매 완료!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 구매한 아이템: {item_name}\n"
                    f"💰 결제 금액: {result['price']:,}골드\n"
                    f"💳 남은 잔고: {user.get('coin', 0):,}골드\n"
                    f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                    f"아이템이 인벤토리에 추가되었습니다!"
                )

                try:
                    seller_msg = (
                        f"💰 <b>경매 판매 완료!</b>\n"
                        f"📦 아이템: {item_name}\n"
                        f"💵 판매가: {result['price']:,}골드\n"
                        f"💸 수수료 (10%): {result['price'] - result['net_price']:,}골드\n"
                        f"💰 받은 금액: {result['net_price']:,}골드"
                    )
                    await context.bot.send_message(chat_id=result["seller_id"], text=seller_msg, parse_mode="HTML")
                except Exception as e:
                    print(f"판매자 알림 전송 실패: {e}")

                kb = [[InlineKeyboardButton("🏪 경매장으로", callback_data=utils.prefix_callback(user["id"], "auction_main"))]]
                await query.edit_message_text(success_msg, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            else:
                await query.edit_message_text(
                    f"❗ <b>구매 실패</b>\n{result}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_list"))]]),
                    parse_mode="HTML"
                )
            return True

        if command == "auction_my_trades":
            user = database.get_user(query.from_user.id)
            text, markup = build_auction_my_trades_menu(user["id"])
            await query.edit_message_text(text, reply_markup=markup, parse_mode="HTML")
            return True

        if command == "auction_my_sales":
            user = database.get_user(query.from_user.id)
            sales = database.get_user_auction_sales(user["id"])
            text = build_trade_history_display(sales, "sales")
            kb = [[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_my_trades"))]]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command == "auction_my_purchases":
            user = database.get_user(query.from_user.id)
            purchases = database.get_user_auction_purchases(user["id"])
            text = build_trade_history_display(purchases, "purchases")
            kb = [[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_my_trades"))]]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        if command == "auction_my_current":
            user = database.get_user(query.from_user.id)
            current = database.get_user_current_auctions(user["id"])
            text = build_trade_history_display(current, "current")
            kb = [[InlineKeyboardButton("⬅️ 뒤로가기", callback_data=utils.prefix_callback(user["id"], "auction_my_trades"))]]
            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")
            return True

        return False
    except Exception as e:
        print(f"경매 콜백 처리 오류: {e}")
        try:
            await query.answer("❗ 처리 중 오류가 발생했습니다.", show_alert=True)
        except Exception:
            pass
        return False
