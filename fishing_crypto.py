# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 암호화폐 모의 거래소.

원본 fishing9.py의 Part 2(코인 데이터/DB 함수) + Part 5(코인 콜백) + Part 8
(코인/관리자 가격조작 명령어)에 흩어져 있던 암호화폐 관련 코드를 하나의
응집된 기능 모듈로 모았다.

`init_crypto_db()`는 원래 두 번 정의돼 있었다 (마지막 정의만 실제로 쓰임).
첫 번째 정의는 crypto_positions(선물) 테이블을 만들었지만 재시작 시 DB에
저장된 가격을 복원하지 않고 항상 초기가로 덮어썼고, 두 번째 정의는 가격을
복원하지만 crypto_positions 테이블 생성이 빠져 있었다. 아래 버전은 두 정의를
합쳐 둘 다 반영한다 (테이블 생성 + 재시작 시 가격 복원).
"""

import json
import random

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import fishing_auth as auth
import fishing_config as config
import fishing_database as database
import fishing_state as state
import fishing_utils as utils


def init_crypto_db():
    """암호화폐 데이터베이스 테이블 초기화 (+ 재시작 시 저장된 가격 복원)"""
    try:
        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            # 코인 가격 테이블
            c.execute('''
                CREATE TABLE IF NOT EXISTS crypto_prices (
                    coin_name TEXT PRIMARY KEY,
                    current_price INTEGER,
                    price_history TEXT,
                    last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # 거래 내역 테이블
            c.execute('''
                CREATE TABLE IF NOT EXISTS crypto_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    trade_type TEXT,
                    coin_name TEXT,
                    amount REAL,
                    price INTEGER,
                    fee INTEGER,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # 선물 포지션 테이블
            c.execute('''
                CREATE TABLE IF NOT EXISTS crypto_positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    coin_name TEXT,
                    position_type TEXT,
                    leverage INTEGER,
                    amount REAL,
                    entry_price INTEGER,
                    liquidation_price INTEGER,
                    margin INTEGER,
                    pnl INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # 초기 가격 데이터 삽입 또는 복원
            for symbol, data in config.CRYPTO_COINS.items():
                c.execute("SELECT current_price FROM crypto_prices WHERE coin_name = ?", (symbol,))
                row = c.fetchone()

                if row:
                    # 저장된 가격이 있으면 메모리에 로드
                    state.current_prices[symbol] = row[0]
                else:
                    # 없으면 초기 가격으로 설정
                    state.current_prices[symbol] = data["initial_price"]
                    c.execute(
                        "INSERT INTO crypto_prices (coin_name, current_price, price_history) VALUES (?, ?, ?)",
                        (symbol, data["initial_price"], json.dumps([data["initial_price"]]))
                    )

            c.execute("COMMIT")
            print("✅ 암호화폐 데이터베이스 테이블 초기화 완료")

    except Exception as e:
        print(f"❌ 암호화폐 DB 초기화 오류: {e}")


def init_crypto_price_data():
    """가격 데이터 초기화 (메모리). current_prices는 init_crypto_db에서 로드됨"""
    for symbol, data in config.CRYPTO_COINS.items():
        if symbol in state.current_prices:
            initial_price = data["initial_price"]
            current = state.current_prices[symbol]
            state.price_changes[symbol] = ((current - initial_price) / initial_price) * 100
        else:
            state.price_changes[symbol] = 0.0


def get_coin_symbol(input_text):
    """입력 텍스트를 코인 심볼로 변환"""
    input_lower = input_text.lower().strip()
    return config.COIN_ALIASES.get(input_lower, input_text.upper())


def init_user_crypto_data(user):
    """사용자 암호화폐 데이터 초기화 (첫 접속시)"""
    if not user.get("crypto_initialized", False):
        user["crypto_balance"] = 0  # 암호화폐 거래용 잔고 (기존 골드와 별도)
        user["crypto_coins"] = {symbol: 0.0 for symbol in config.CRYPTO_COINS.keys()}
        user["crypto_positions"] = []  # 활성 선물 포지션
        user["crypto_trades_count"] = 0
        user["crypto_total_pnl"] = 0
        user["crypto_initialized"] = True
        return True
    return False


def build_crypto_main_text(user):
    """암호화폐 메인 화면 텍스트 생성"""
    lines = [
        "🪙 <b>가상 암호화폐 거래소</b>",
        "━━━━━━━━━━━━━━━━━━━━━━━━━"
    ]

    # 코인 목록
    for i, (symbol, data) in enumerate(config.CRYPTO_COINS.items(), 1):
        price = state.current_prices.get(symbol, data["initial_price"])
        change = state.price_changes.get(symbol, 0)

        if change > 0:
            change_emoji = "📈"
            change_text = f"+{change:.1f}%"
        elif change < 0:
            change_emoji = "📉"
            change_text = f"{change:.1f}%"
        else:
            change_emoji = "➖"
            change_text = "0.0%"

        lines.append(f"{i}️⃣ {data['name']} ({symbol}): {price:,}골드 ({change_emoji} {change_text})")

    lines.extend([
        "━━━━━━━━━━━━━━━━━━━━━━━━━",
        f"💰 거래 잔고: {user.get('coin', 0):,}골드",
        f"📊 포트폴리오 가치: {calculate_crypto_portfolio_value(user):,}골드"
    ])

    return "\n".join(lines)


def build_crypto_main_keyboard(user_id):
    """암호화폐 메인 키보드 생성"""
    # 코인 선택 버튼 (1-5)
    coin_buttons = []
    for i in range(1, 6):
        coin_buttons.append(InlineKeyboardButton(f"{i}️⃣", callback_data=utils.prefix_callback(user_id, f"crypto_detail_{i}")))

    kb = [
        coin_buttons,
        [InlineKeyboardButton("💼 내 자산", callback_data=utils.prefix_callback(user_id, "crypto_portfolio"))]
    ]

    return InlineKeyboardMarkup(kb)


def calculate_crypto_portfolio_value(user):
    """포트폴리오 총 가치 계산"""
    total_value = user.get("coin", 0)  # 기본 골드

    # 보유 코인 가치
    crypto_coins = user.get("crypto_coins", {})
    for symbol, amount in crypto_coins.items():
        if amount > 0:
            price = state.current_prices.get(symbol, 0)
            total_value += int(amount * price)

    return total_value


def save_crypto_trade_history(trade_data):
    """거래 내역 데이터베이스 저장"""
    try:
        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT INTO crypto_trades (user_id, trade_type, coin_name, amount, price, fee)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                trade_data["user_id"],
                trade_data["type"],
                trade_data["symbol"],
                trade_data["amount"],
                trade_data["price"],
                trade_data["fee"]
            ))
            conn.commit()

    except Exception as e:
        print(f"거래 내역 저장 오류: {e}")


async def update_crypto_prices(context: ContextTypes.DEFAULT_TYPE):
    """코인 가격 업데이트 (주기적 실행)"""
    try:
        for symbol in config.CRYPTO_COINS.keys():
            # 관리자 조작이 있으면 우선 적용
            if symbol in state.admin_price_manipulation:
                manipulation = state.admin_price_manipulation.pop(symbol)
                direction = manipulation["direction"]
                amount = manipulation["amount"]

                if direction == "up":
                    multiplier = 1 + (amount / 100)
                else:  # down
                    multiplier = 1 - (amount / 100)

                new_price = int(state.current_prices[symbol] * multiplier)
                state.current_prices[symbol] = max(1, new_price)  # 최소 1골드

                # 변동률 계산
                old_price = config.CRYPTO_COINS[symbol]["initial_price"]
                state.price_changes[symbol] = ((state.current_prices[symbol] - old_price) / old_price) * 100

                print(f"🎛️ 관리자 조작: {symbol} -> {state.current_prices[symbol]:,}골드")
                continue

            # 자연스러운 가격 변동
            change_percent = random.uniform(-0.7, 0.7)  # -5% ~ +5%
            multiplier = 1 + (change_percent / 100)

            new_price = int(state.current_prices[symbol] * multiplier)
            state.current_prices[symbol] = max(1, new_price)  # 최소 1골드

            # 24시간 변동률 계산
            old_price = config.CRYPTO_COINS[symbol]["initial_price"]
            state.price_changes[symbol] = ((state.current_prices[symbol] - old_price) / old_price) * 100

        # 데이터베이스에 가격 저장
        try:
            with database.get_db_connection() as conn:
                c = conn.cursor()
                for symbol, price in state.current_prices.items():
                    c.execute('''
                        UPDATE crypto_prices
                        SET current_price = ?, last_updated = CURRENT_TIMESTAMP
                        WHERE coin_name = ?
                    ''', (price, symbol))
                conn.commit()
        except Exception as e:
            print(f"가격 DB 저장 오류: {e}")

    except Exception as e:
        print(f"가격 업데이트 오류: {e}")


async def handle_crypto_detail(query, context, command):
    """코인 상세 정보 표시"""
    try:
        coin_num = int(command.split("_")[-1])
        symbols = list(config.CRYPTO_COINS.keys())
        symbol = symbols[coin_num - 1]

        user = database.get_user(query.from_user.id)
        coin_data = config.CRYPTO_COINS[symbol]
        price = state.current_prices.get(symbol, coin_data["initial_price"])
        change = state.price_changes.get(symbol, 0)

        change_emoji = "📈" if change > 0 else "📉" if change < 0 else "➖"
        change_text = f"{change:+.1f}%" if change != 0 else "0.0%"

        text = (
            f"📊 <b>{coin_data['name']} ({symbol}) 상세</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"현재가: {price:,}골드 ({change_emoji} {change_text})\n"
            f"24시간 최고: {int(price * 1.1):,}골드\n"
            f"24시간 최저: {int(price * 0.9):,}골드\n"
            f"\n📈 최근 변동:\n"
            f"10분전: +2.1% → 5분전: -0.8% → 현재: {change_text}\n"
        )

        kb = [
            [InlineKeyboardButton("⬅️ 뒤로", callback_data=utils.prefix_callback(user["id"], "crypto_back"))]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")

    except Exception as e:
        print(f"코인 상세 표시 오류: {e}")
        await query.answer("❗ 오류가 발생했습니다.", show_alert=True)


async def handle_crypto_portfolio(query, context):
    """포트폴리오 표시"""
    try:
        user = database.get_user(query.from_user.id)
        init_user_crypto_data(user)

        # 보유 코인 계산
        crypto_coins = user.get("crypto_coins", {})
        total_crypto_value = 0
        coin_lines = []

        for symbol, amount in crypto_coins.items():
            if amount > 0:
                price = state.current_prices.get(symbol, 0)
                value = int(amount * price)
                total_crypto_value += value

                # 초기 가격 대비 수익률 계산 (변동률이 아닌 수익률)
                initial_price = config.CRYPTO_COINS[symbol]["initial_price"]
                profit_rate = ((price - initial_price) / initial_price) * 100

                # 수익률 표시
                if profit_rate > 0:
                    rate_emoji = "📈"
                    rate_text = f"+{profit_rate:.1f}%"
                elif profit_rate < 0:
                    rate_emoji = "📉"
                    rate_text = f"{profit_rate:.1f}%"
                else:
                    rate_emoji = "➖"
                    rate_text = "0.0%"

                # 가독성 개선: 큰 숫자는 K, M, B 단위로
                if value >= 1000000000000:  # 1조 이상
                    value_display = f"{value/1000000000000:.1f}T"
                elif value >= 1000000000:  # 10억 이상
                    value_display = f"{value/1000000000:.1f}B"
                elif value >= 1000000:  # 100만 이상
                    value_display = f"{value/1000000:.1f}M"
                elif value >= 1000:  # 1000 이상
                    value_display = f"{value/1000:.1f}K"
                else:
                    value_display = f"{value:,}"

                coin_lines.append(f"├── {symbol}: {amount:.1f}개 ({value_display}골드) {rate_emoji} 수익률: {rate_text}")

        if not coin_lines:
            coin_lines.append("└── 보유 코인 없음")
        else:
            coin_lines[-1] = coin_lines[-1].replace("├──", "└──")

        # 총 평가액도 단위 표시
        if total_crypto_value >= 1000000000000:
            total_display = f"{total_crypto_value/1000000000000:.1f}T"
        elif total_crypto_value >= 1000000000:
            total_display = f"{total_crypto_value/1000000000:.1f}B"
        elif total_crypto_value >= 1000000:
            total_display = f"{total_crypto_value/1000000:.1f}M"
        elif total_crypto_value >= 1000:
            total_display = f"{total_crypto_value/1000:.1f}K"
        else:
            total_display = f"{total_crypto_value:,}"

        text = (
            f"📊 <b>내 포트폴리오</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💰 거래 잔고: {user.get('coin', 0):,}골드\n"
            f"\n🪙 보유 코인:\n"
            + "\n".join(coin_lines) +
            f"\n└── 총 평가: {total_display}골드\n"
        )

        kb = [
            [InlineKeyboardButton("⬅️ 뒤로", callback_data=utils.prefix_callback(user["id"], "crypto_back"))]
        ]

        await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")

    except Exception as e:
        print(f"포트폴리오 표시 오류: {e}")
        await query.answer("❗ 오류가 발생했습니다.", show_alert=True)


async def handle_crypto_back(query, context):
    """메인 화면으로 돌아가기"""
    try:
        user = database.get_user(query.from_user.id)
        text = build_crypto_main_text(user)
        keyboard = build_crypto_main_keyboard(user["id"])

        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")

    except Exception as e:
        print(f"메인 화면 돌아가기 오류: {e}")
        await query.answer("❗ 오류가 발생했습니다.", show_alert=True)


@auth.require_auth
async def crypto_main_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/코인 명령어 - 메인 화면"""
    try:
        user = database.get_user(update.effective_user.id, update.effective_user.username)

        # 첫 접속시 암호화폐 데이터 초기화
        if init_user_crypto_data(user):
            database.save_user(user["id"])
            await update.message.reply_text(
                "🎉 암호화폐 거래 계정이 생성되었습니다!\n"
                "기존 골드로 코인을 거래할 수 있어요."
            )

        # 메인 화면 구성
        text = build_crypto_main_text(user)
        keyboard = build_crypto_main_keyboard(user["id"])

        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")

    except Exception as e:
        print(f"암호화폐 메인 명령어 오류: {e}")
        await update.message.reply_text("❗ 오류가 발생했습니다.")


@auth.require_auth
async def crypto_buy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/코인매수 명령어"""
    try:
        # 직접 파싱
        parts = update.message.text.split()
        if len(parts) < 3:
            await update.message.reply_text("⚠️ 사용법: /코인매수 <코인> <수량>\n예: /코인매수 btc 1.5")
            return

        coin_input = parts[1]
        try:
            amount = float(parts[2])
            if amount <= 0 or amount > 999999:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("⚠️ 올바른 수량을 입력하세요.")
            return

        # 코인 심볼 변환
        symbol = get_coin_symbol(coin_input)
        if symbol not in config.CRYPTO_COINS:
            await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.\n사용 가능: BTC, ETH, TUN, SAL, KRL")
            return

        user = database.get_user(update.effective_user.id, update.effective_user.username)
        init_user_crypto_data(user)

        # 매수 처리
        coin_data = config.CRYPTO_COINS[symbol]
        price = state.current_prices.get(symbol, coin_data["initial_price"])
        cost = int(amount * price)
        fee = int(cost * 0.001)  # 0.1% 수수료
        total_needed = cost + fee

        if user.get("coin", 0) < total_needed:
            await update.message.reply_text(f"❗ 골드가 부족합니다.\n필요: {total_needed:,}골드 / 보유: {user.get('coin', 0):,}골드")
            return

        # 거래 실행
        user["coin"] -= total_needed
        if "crypto_coins" not in user:
            user["crypto_coins"] = {}
        user["crypto_coins"][symbol] = user["crypto_coins"].get(symbol, 0) + amount

        database.save_user(user["id"])

        # 거래 내역 저장
        trade_data = {
            "user_id": user["id"],
            "type": "buy",
            "symbol": symbol,
            "amount": amount,
            "price": price,
            "fee": fee
        }
        save_crypto_trade_history(trade_data)

        result_text = (
            f"✅ <b>매수 완료!</b>\n"
            f"🪙 {coin_data['name']} {amount}개 매수\n"
            f"💰 지불: {total_needed:,}골드 (수수료: {fee:,}골드)"
        )
        await update.message.reply_text(result_text, parse_mode="HTML")

    except Exception as e:
        print(f"코인 매수 오류: {e}")
        await update.message.reply_text("❗ 매수 처리 중 오류가 발생했습니다.")


@auth.require_auth
async def crypto_sell_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/코인매도 명령어"""
    try:
        # 직접 파싱
        parts = update.message.text.split()
        if len(parts) < 3:
            await update.message.reply_text("⚠️ 사용법: /코인매도 <코인> <수량>\n예: /코인매도 btc 1.5")
            return

        coin_input = parts[1]
        try:
            amount = float(parts[2])
            if amount <= 0:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("⚠️ 올바른 수량을 입력하세요.")
            return

        # 코인 심볼 변환
        symbol = get_coin_symbol(coin_input)
        if symbol not in config.CRYPTO_COINS:
            await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.")
            return

        user = database.get_user(update.effective_user.id, update.effective_user.username)
        init_user_crypto_data(user)

        # 보유량 확인
        crypto_coins = user.get("crypto_coins", {})
        owned_amount = crypto_coins.get(symbol, 0)

        if owned_amount < amount:
            await update.message.reply_text(f"❗ {config.CRYPTO_COINS[symbol]['name']}이 부족합니다.\n보유: {owned_amount}개 / 판매 요청: {amount}개")
            return

        # 매도 처리
        coin_data = config.CRYPTO_COINS[symbol]
        price = state.current_prices.get(symbol, coin_data["initial_price"])
        revenue = int(amount * price)
        fee = int(revenue * 0.001)  # 0.1% 수수료
        total_receive = revenue - fee

        # 거래 실행
        user["coin"] += total_receive
        user["crypto_coins"][symbol] -= amount

        database.save_user(user["id"])

        # 거래 내역 저장
        trade_data = {
            "user_id": user["id"],
            "type": "sell",
            "symbol": symbol,
            "amount": amount,
            "price": price,
            "fee": fee
        }
        save_crypto_trade_history(trade_data)

        result_text = (
            f"✅ <b>매도 완료!</b>\n"
            f"🪙 {coin_data['name']} {amount}개 매도\n"
            f"💰 수령: {total_receive:,}골드 (수수료: {fee:,}골드)"
        )
        await update.message.reply_text(result_text, parse_mode="HTML")

    except Exception as e:
        print(f"코인 매도 오류: {e}")
        await update.message.reply_text("❗ 매도 처리 중 오류가 발생했습니다.")


@auth.admin_only
async def admin_price_up_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/상승 명령어 - 관리자 전용"""
    try:
        # 직접 파싱
        parts = update.message.text.split()
        if len(parts) < 3:
            await update.message.reply_text("⚠️ 사용법: /상승 <코인> <퍼센트>\n예: /상승 btc 10")
            return

        coin_input = parts[1]
        try:
            percent = float(parts[2])
            if percent <= 0 or percent > 100:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("⚠️ 올바른 퍼센트를 입력하세요. (1-100)")
            return

        symbol = get_coin_symbol(coin_input)
        if symbol not in config.CRYPTO_COINS:
            await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.")
            return

        # 관리자 조작 예약
        state.admin_price_manipulation[symbol] = {
            "direction": "up",
            "amount": percent,
            "admin_id": update.effective_user.id
        }

        await update.message.reply_text(f"📈 {config.CRYPTO_COINS[symbol]['name']} 가격이 {percent}% 상승 예약되었습니다.")

    except Exception as e:
        print(f"관리자 가격 상승 오류: {e}")
        await update.message.reply_text("❗ 가격 조작 중 오류가 발생했습니다.")


@auth.admin_only
async def admin_price_down_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/하락 명령어 - 관리자 전용"""
    try:
        # 직접 파싱
        parts = update.message.text.split()
        if len(parts) < 3:
            await update.message.reply_text("⚠️ 사용법: /하락 <코인> <퍼센트>\n예: /하락 btc 10")
            return

        coin_input = parts[1]
        try:
            percent = float(parts[2])
            if percent <= 0 or percent > 100:
                raise ValueError()
        except ValueError:
            await update.message.reply_text("⚠️ 올바른 퍼센트를 입력하세요. (1-100)")
            return

        symbol = get_coin_symbol(coin_input)
        if symbol not in config.CRYPTO_COINS:
            await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.")
            return

        # 관리자 조작 예약
        state.admin_price_manipulation[symbol] = {
            "direction": "down",
            "amount": percent,
            "admin_id": update.effective_user.id
        }

        await update.message.reply_text(f"📉 {config.CRYPTO_COINS[symbol]['name']} 가격이 {percent}% 하락 예약되었습니다.")

    except Exception as e:
        print(f"관리자 가격 하락 오류: {e}")
        await update.message.reply_text("❗ 가격 조작 중 오류가 발생했습니다.")
