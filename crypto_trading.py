#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 암호화폐 거래 모듈 (완전 분리형)
기존 fishing.py와 완전 독립적으로 작동하는 암호화폐 거래 시스템
"""

import asyncio
import random
import datetime
import sqlite3
import json
import math
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =============================================================================
# 코인 데이터 정의
# =============================================================================

# 가상 코인 5종 정의 (SAL → PEN 변경)
CRYPTO_COINS = {
    "BTC": {"name": "비트코인", "symbol": "BTC", "initial_price": 50000000},
    "ETH": {"name": "이더리움", "symbol": "ETH", "initial_price": 3500000},
    "TUN": {"name": "참치코인", "symbol": "TUN", "initial_price": 1000000},
    "PEN": {"name": "펭구코인", "symbol": "PEN", "initial_price": 300000},
    "KRL": {"name": "크릴코인", "symbol": "KRL", "initial_price": 150000}
}

# 줄임말 매핑 (SAL 관련 별칭 모두 PEN으로 변경)
COIN_ALIASES = {
    "btc": "BTC", "비트": "BTC", "비트코인": "BTC", "1": "BTC", "1번": "BTC",
    "eth": "ETH", "이더": "ETH", "이더리움": "ETH", "2": "ETH", "2번": "ETH",
    "tun": "TUN", "참치": "TUN", "참치코인": "TUN", "3": "TUN", "3번": "TUN",
    "pen": "PEN", "펭구": "PEN", "펭구코인": "PEN", "4": "PEN", "4번": "PEN",
    "krl": "KRL", "크릴": "KRL", "크릴코인": "KRL", "5": "KRL", "5번": "KRL"
}

# 현재 코인 가격 (메모리 저장)
current_prices = {}
price_changes = {}  # 24시간 변동률
admin_price_manipulation = {}  # 관리자 조작 대기 목록

# 대기 상태 관리
pending_crypto_trades = {}
pending_futures_trades = {}

# =============================================================================
# 암호화폐 거래 봇 클래스
# =============================================================================

class CryptoTradingBot:
    def __init__(self, shared_users, shared_db_file, shared_admins):
        self.users = shared_users
        self.db_file = shared_db_file
        self.admins = shared_admins

        # 가격 데이터 초기화
        self.init_price_data()

    def init_price_data(self):
        """가격 데이터 초기화"""
        global current_prices, price_changes

        for symbol, data in CRYPTO_COINS.items():
            current_prices[symbol] = data["initial_price"]
            price_changes[symbol] = 0.0

    def init_crypto_db(self):
        """암호화폐 전용 데이터베이스 테이블 초기화"""
        try:
            # 기존 fishing.py의 get_db_connection 사용
            from fishing import get_db_connection

            with get_db_connection() as conn:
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

                # 초기 가격 데이터 삽입
                for symbol, data in CRYPTO_COINS.items():
                    c.execute('''
                        INSERT OR IGNORE INTO crypto_prices (coin_name, current_price, price_history)
                        VALUES (?, ?, ?)
                    ''', (symbol, data["initial_price"], json.dumps([data["initial_price"]])))

                c.execute("COMMIT")
                print("✅ 암호화폐 데이터베이스 테이블 초기화 완료")

        except Exception as e:
            print(f"❌ 암호화폐 DB 초기화 오류: {e}")

    def get_coin_symbol(self, input_text):
        """입력 텍스트를 코인 심볼로 변환"""
        input_lower = input_text.lower().strip()
        return COIN_ALIASES.get(input_lower, input_text.upper())

    def init_user_crypto_data(self, user):
        """사용자 암호화폐 데이터 초기화 (첫 접속시)"""
        if not user.get("crypto_initialized", False):
            user["crypto_balance"] = 0  # 암호화폐 거래용 잔고 (기존 골드와 별도)
            user["crypto_coins"] = {symbol: 0.0 for symbol in CRYPTO_COINS.keys()}
            user["crypto_positions"] = []  # 활성 선물 포지션
            user["crypto_trades_count"] = 0
            user["crypto_total_pnl"] = 0
            user["crypto_initialized"] = True
            return True
        return False

    # =============================================================================
    # 가격 엔진 시스템
    # =============================================================================

    async def update_prices(self, context: ContextTypes.DEFAULT_TYPE):
        """매분 가격 업데이트 (job)"""
        try:
            from fishing import get_db_connection

            # 관리자 가격 조작 확인
            for symbol, change_percent in list(admin_price_manipulation.items()):
                if symbol in CRYPTO_COINS:
                    old_price = current_prices.get(symbol, CRYPTO_COINS[symbol]["initial_price"])
                    new_price = int(old_price * (1 + change_percent / 100))
                    
                    # 최소/최대 가격 제한
                    min_price = int(CRYPTO_COINS[symbol]["initial_price"] * 0.01)
                    max_price = int(CRYPTO_COINS[symbol]["initial_price"] * 100)
                    new_price = max(min_price, min(max_price, new_price))
                    
                    current_prices[symbol] = new_price
                    price_changes[symbol] = change_percent
                    del admin_price_manipulation[symbol]
                    
                    print(f"📊 관리자 가격 조작: {symbol} → {new_price:,}골드 ({change_percent:+.1f}%)")

            # 일반 가격 변동 (1분마다)
            for symbol, data in CRYPTO_COINS.items():
                if symbol not in admin_price_manipulation:
                    # 변동 범위: -3% ~ +3%
                    change = random.uniform(-3, 3)
                    
                    # 변동 누적 (최대 ±50%)
                    total_change = price_changes.get(symbol, 0) + change
                    total_change = max(-50, min(50, total_change))
                    
                    old_price = current_prices.get(symbol, data["initial_price"])
                    new_price = int(old_price * (1 + change / 100))
                    
                    # 최소/최대 가격 제한
                    min_price = int(data["initial_price"] * 0.1)
                    max_price = int(data["initial_price"] * 10)
                    new_price = max(min_price, min(max_price, new_price))
                    
                    current_prices[symbol] = new_price
                    price_changes[symbol] = total_change

            # DB에 저장
            with get_db_connection() as conn:
                c = conn.cursor()
                for symbol, price in current_prices.items():
                    c.execute('''
                        UPDATE crypto_prices SET current_price = ?, last_updated = CURRENT_TIMESTAMP
                        WHERE coin_name = ?
                    ''', (price, symbol))
                conn.commit()

        except Exception as e:
            print(f"가격 업데이트 오류: {e}")

    async def check_liquidations(self, context: ContextTypes.DEFAULT_TYPE):
        """강제청산 확인 (1분마다)"""
        try:
            from fishing import get_db_connection, users
            
            with get_db_connection() as conn:
                c = conn.cursor()
                
                # 활성 포지션 조회
                c.execute('''
                    SELECT * FROM crypto_positions WHERE status = 'active'
                ''')
                
                positions = c.fetchall()
                
                for pos in positions:
                    user_id = pos[1]
                    symbol = pos[2]
                    position_type = pos[3]
                    leverage = pos[4]
                    amount = pos[5]
                    entry_price = pos[6]
                    margin = pos[8]
                    
                    current_price = current_prices.get(symbol, entry_price)
                    
                    # PnL 계산
                    if position_type == "long":
                        pnl = int((current_price - entry_price) * amount)
                    else:  # short
                        pnl = int((entry_price - current_price) * amount)
                    
                    # 손실률 계산
                    loss_rate = abs(pnl) / margin if margin > 0 else 0
                    
                    # 강제청산 조건: 손실이 증거금의 80% 초과
                    if pnl < 0 and loss_rate > 0.8:
                        # 청산 처리
                        c.execute('''
                            UPDATE crypto_positions SET status = 'liquidated', pnl = ?
                            WHERE id = ?
                        ''', (pnl, pos[0]))
                        
                        # 사용자에게 알림
                        user = users.get(user_id)
                        if user:
                            try:
                                await context.bot.send_message(
                                    chat_id=user_id,
                                    text=f"⚠️ 강제청산 발생!\n"
                                         f"{symbol} {position_type.upper()} 포지션\n"
                                         f"손실: {abs(pnl):,}골드"
                                )
                            except Exception as e:
                                print(f"청산 알림 전송 실패: {user_id} - {e}")

        except Exception as e:
            print(f"강제청산 체크 오류: {e}")

    # =============================================================================
    # 현물 거래 시스템
    # =============================================================================

    async def crypto_main_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/코인 명령어 - 메인 화면"""
        try:
            from fishing import check_maintenance, check_chat, get_user, save_user

            if await check_maintenance(update, context):
                return
            if update.effective_chat.type != "private":
                if not await check_chat(update, context):
                    return

            user = get_user(update.effective_user.id, update.effective_user.username)

            # 첫 접속시 암호화폐 데이터 초기화
            if self.init_user_crypto_data(user):
                save_user(user["id"])
                await update.message.reply_text(
                    "🎉 암호화폐 거래 계정이 생성되었습니다!\n"
                    "기존 골드로 코인을 거래할 수 있어요."
                )

            # 메인 화면 구성
            text = self.build_crypto_main_text(user)
            keyboard = self.build_crypto_main_keyboard(user["id"])

            await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")

        except Exception as e:
            print(f"암호화폐 메인 명령어 오류: {e}")
            await update.message.reply_text("❗ 오류가 발생했습니다.")

    def build_crypto_main_text(self, user):
        """암호화폐 메인 화면 텍스트 생성"""
        lines = [
            "🪙 <b>가상 암호화폐 거래소</b>",
            "━━━━━━━━━━━━━━━━━━━━━━━━━"
        ]

        # 코인 목록
        for i, (symbol, data) in enumerate(CRYPTO_COINS.items(), 1):
            price = current_prices.get(symbol, data["initial_price"])
            change = price_changes.get(symbol, 0)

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
            f"📊 포트폴리오 가치: {self.calculate_portfolio_value(user):,}골드"
        ])

        return "\n".join(lines)

    def build_crypto_main_keyboard(self, user_id):
        """암호화폐 메인 키보드 생성"""
        from fishing import prefix_callback

        # 코인 선택 버튼 (1-5)
        coin_buttons = []
        for i in range(1, 6):
            coin_buttons.append(InlineKeyboardButton(f"{i}️⃣", callback_data=prefix_callback(user_id, f"crypto_detail_{i}")))

        kb = [
            coin_buttons,
            [InlineKeyboardButton("💼 내 자산", callback_data=prefix_callback(user_id, "crypto_portfolio"))]
        ]

        return InlineKeyboardMarkup(kb)

    def calculate_portfolio_value(self, user):
        """포트폴리오 총 가치 계산"""
        total_value = user.get("coin", 0)  # 기본 골드

        # 보유 코인 가치
        crypto_coins = user.get("crypto_coins", {})
        for symbol, amount in crypto_coins.items():
            if amount > 0:
                price = current_prices.get(symbol, 0)
                total_value += int(amount * price)

        return total_value

    async def crypto_buy_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/코인매수 명령어"""
        try:
            from fishing import check_maintenance, check_chat, get_user

            if await check_maintenance(update, context):
                return
            if update.effective_chat.type != "private":
                if not await check_chat(update, context):
                    return

            # 명령어 파싱: /코인매수 btc 1.5
            if len(context.args) < 2:
                await update.message.reply_text("⚠️ 사용법: /코인매수 <코인> <수량>\n예: /코인매수 btc 1.5")
                return

            coin_input = context.args[0]
            try:
                amount = float(context.args[1])
                if amount <= 0 or amount > 999999:
                    raise ValueError()
            except ValueError:
                await update.message.reply_text("⚠️ 올바른 수량을 입력하세요.")
                return

            symbol = self.get_coin_symbol(coin_input)
            if symbol not in CRYPTO_COINS:
                await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.\n사용 가능: BTC, ETH, TUN, PEN, KRL")
                return

            user = get_user(update.effective_user.id, update.effective_user.username)
            self.init_user_crypto_data(user)

            # 매수 처리
            coin_data = CRYPTO_COINS[symbol]
            price = current_prices.get(symbol, coin_data["initial_price"])
            total_cost = int(amount * price)
            fee = int(total_cost * 0.01)  # 1% 수수료
            total_needed = total_cost + fee

            # 거래 확인 UI 생성
            trade_id = f"buy_{symbol}_{amount}_{int(datetime.datetime.now().timestamp())}"
            pending_crypto_trades[trade_id] = {
                "user_id": user["id"],
                "type": "buy",
                "symbol": symbol,
                "amount": amount,
                "price": price,
                "total_cost": total_cost,
                "fee": fee,
                "total_needed": total_needed
            }

            text, keyboard = self.build_trade_confirm_ui(trade_id, "buy")
            await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")

        except Exception as e:
            print(f"코인 매수 명령어 오류: {e}")
            await update.message.reply_text("❗ 매수 처리 중 오류가 발생했습니다.")

    async def crypto_sell_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/코인매도 명령어"""
        try:
            from fishing import check_maintenance, check_chat, get_user

            if await check_maintenance(update, context):
                return
            if update.effective_chat.type != "private":
                if not await check_chat(update, context):
                    return

            # 명령어 파싱
            if len(context.args) < 2:
                await update.message.reply_text("⚠️ 사용법: /코인매도 <코인> <수량>\n예: /코인매도 eth 0.5")
                return

            coin_input = context.args[0]
            try:
                amount = float(context.args[1])
                if amount <= 0:
                    raise ValueError()
            except ValueError:
                await update.message.reply_text("⚠️ 올바른 수량을 입력하세요.")
                return

            symbol = self.get_coin_symbol(coin_input)
            if symbol not in CRYPTO_COINS:
                await update.message.reply_text("⚠️ 지원하지 않는 코인입니다.\n사용 가능: BTC, ETH, TUN, PEN, KRL")
                return

            user = get_user(update.effective_user.id, update.effective_user.username)
            self.init_user_crypto_data(user)

            # 보유량 확인
            owned_amount = user.get("crypto_coins", {}).get(symbol, 0)
            if owned_amount < amount:
                await update.message.reply_text(f"❗ 보유량이 부족합니다. 보유: {owned_amount} {symbol}")
                return

            # 거래 정보 계산
            price = current_prices.get(symbol, CRYPTO_COINS[symbol]["initial_price"])
            total_value = int(amount * price)
            fee = int(total_value * 0.01)  # 1% 수수료
            total_receive = total_value - fee

            # 거래 확인 UI 생성
            trade_id = f"sell_{symbol}_{amount}_{int(datetime.datetime.now().timestamp())}"
            pending_crypto_trades[trade_id] = {
                "user_id": user["id"],
                "type": "sell",
                "symbol": symbol,
                "amount": amount,
                "price": price,
                "total_value": total_value,
                "fee": fee,
                "total_receive": total_receive
            }

            text, keyboard = self.build_trade_confirm_ui(trade_id, "sell")
            await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")

        except Exception as e:
            print(f"코인 매도 명령어 오류: {e}")
            await update.message.reply_text("❗ 매도 처리 중 오류가 발생했습니다.")

    def build_trade_confirm_ui(self, trade_id, trade_type):
        """거래 확인 UI 생성"""
        from fishing import prefix_callback

        trade_data = pending_crypto_trades.get(trade_id)
        if not trade_data:
            return "❗ 거래 정보를 찾을 수 없습니다.", None

        symbol = trade_data["symbol"]
        amount = trade_data["amount"]
        price = trade_data["price"]
        fee = trade_data["fee"]

        if trade_type == "buy":
            text = (
                f"🪙 <b>매수 확인</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"코인: {CRYPTO_COINS[symbol]['name']} ({symbol})\n"
                f"수량: {amount} 개\n"
                f"단가: {price:,} 골드\n"
                f"총액: {trade_data['total_cost']:,} 골드\n"
                f"수수료 (1%): {fee:,} 골드\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💰 필요 금액: {trade_data['total_needed']:,} 골드"
            )
        else:  # sell
            text = (
                f"🪙 <b>매도 확인</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"코인: {CRYPTO_COINS[symbol]['name']} ({symbol})\n"
                f"수량: {amount} 개\n"
                f"단가: {price:,} 골드\n"
                f"총액: {trade_data['total_value']:,} 골드\n"
                f"수수료 (1%): {fee:,} 골드\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💵 받을 금액: {trade_data['total_receive']:,} 골드"
            )

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ 확인", callback_data=prefix_callback(trade_data["user_id"], f"crypto_trade_confirm_{trade_id}")),
                InlineKeyboardButton("❌ 취소", callback_data=prefix_callback(trade_data["user_id"], f"crypto_trade_cancel_{trade_id}"))
            ]
        ])

        return text, keyboard

    # =============================================================================
    # 관리자 명령어
    # =============================================================================

    async def admin_price_up_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/상승 명령어 - 관리자 전용 가격 상승"""
        try:
            from fishing import check_maintenance

            if await check_maintenance(update, context):
                return

            if update.effective_user.id not in self.admins:
                await update.message.reply_text("⛔ 권한이 없습니다.")
                return

            # 명령어 파싱: /상승 btc 50
            if len(context.args) < 2:
                await update.message.reply_text("⚠️ 사용법: /상승 <코인> <퍼센트>\n예: /상승 btc 50")
                return

            coin_input = context.args[0]
            try:
                percent = float(context.args[1])
                if percent <= 0 or percent > 1000:
                    raise ValueError()
            except ValueError:
                await update.message.reply_text("⚠️ 올바른 퍼센트를 입력하세요. (1-1000)")
                return

            symbol = self.get_coin_symbol(coin_input)
            if symbol not in CRYPTO_COINS:
                await update.message.reply_text(f"❗ 알 수 없는 코인입니다: {coin_input}")
                return

            # 가격 조작 예약
            admin_price_manipulation[symbol] = percent

            await update.message.reply_text(
                f"📈 {CRYPTO_COINS[symbol]['name']} ({symbol}) +{percent}% 상승 예약\n"
                f"다음 가격 업데이트에 반영됩니다."
            )

        except Exception as e:
            print(f"관리자 가격 상승 오류: {e}")
            await update.message.reply_text("❗ 가격 조작 중 오류가 발생했습니다.")

    async def admin_price_down_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """/하락 명령어 - 관리자 전용 가격 하락"""
        try:
            from fishing import check_maintenance

            if await check_maintenance(update, context):
                return

            if update.effective_user.id not in self.admins:
                await update.message.reply_text("⛔ 권한이 없습니다.")
                return

            # 명령어 파싱: /하락 eth 30
            if len(context.args) < 2:
                await update.message.reply_text("⚠️ 사용법: /하락 <코인> <퍼센트>\n예: /하락 eth 30")
                return

            coin_input = context.args[0]
            try:
                percent = float(context.args[1])
                if percent <= 0 or percent > 100:
                    raise ValueError()
            except ValueError:
                await update.message.reply_text("⚠️ 올바른 퍼센트를 입력하세요. (1-100)")
                return

            symbol = self.get_coin_symbol(coin_input)
            if symbol not in CRYPTO_COINS:
                await update.message.reply_text(f"❗ 알 수 없는 코인입니다: {coin_input}")
                return

            # 가격 조작 예약 (음수로)
            admin_price_manipulation[symbol] = -percent

            await update.message.reply_text(
                f"📉 {CRYPTO_COINS[symbol]['name']} ({symbol}) -{percent}% 하락 예약\n"
                f"다음 가격 업데이트에 반영됩니다."
            )

        except Exception as e:
            print(f"관리자 가격 하락 오류: {e}")
            await update.message.reply_text("❗ 가격 조작 중 오류가 발생했습니다.")

    # =============================================================================
    # 콜백 핸들러 시스템
    # =============================================================================

    async def crypto_callback_handler(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """암호화폐 관련 콜백 처리"""
        try:
            query = update.callback_query
            data = query.data

            # 콜백 데이터 파싱
            if "_" in data:
                parts = data.split("_")
                if len(parts) >= 2 and parts[0].isdigit():
                    # 사용자 ID 접두사 제거
                    data = "_".join(parts[1:])
                else:
                    command = data
            else:
                command = data

            # 콜백 라우팅
            if command.startswith("crypto_detail_"):
                await self.handle_crypto_detail(query, context, command)
            elif command.startswith("crypto_portfolio"):
                await self.handle_crypto_portfolio(query, context)
            elif command.startswith("crypto_trade_confirm_"):
                await self.handle_crypto_trade_confirm(query, context, command)
            elif command.startswith("crypto_trade_cancel_"):
                await self.handle_crypto_trade_cancel(query, context, command)
            elif command.startswith("futures_trade_confirm_"):
                await self.handle_futures_trade_confirm(query, context, command)
            elif command.startswith("futures_trade_cancel_"):
                await self.handle_futures_trade_cancel(query, context, command)
            elif command == "crypto_back":
                await self.handle_crypto_back(query, context)

        except Exception as e:
            print(f"암호화폐 콜백 오류: {e}")
            try:
                await query.answer("❗ 처리 중 오류가 발생했습니다.", show_alert=True)
            except Exception:
                pass

    async def handle_crypto_detail(self, query, context, command):
        """코인 상세 정보 표시"""
        try:
            from fishing import get_user, prefix_callback

            coin_num = int(command.split("_")[-1])
            symbols = list(CRYPTO_COINS.keys())
            symbol = symbols[coin_num - 1]

            user = get_user(query.from_user.id)
            coin_data = CRYPTO_COINS[symbol]
            price = current_prices.get(symbol, coin_data["initial_price"])
            change = price_changes.get(symbol, 0)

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
                [InlineKeyboardButton("⬅️ 뒤로", callback_data=prefix_callback(user["id"], "crypto_back"))]
            ]

            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")

        except Exception as e:
            print(f"코인 상세 표시 오류: {e}")
            await query.answer("❗ 오류가 발생했습니다.", show_alert=True)

    async def handle_crypto_portfolio(self, query, context):
        """포트폴리오 표시"""
        try:
            from fishing import get_user, prefix_callback

            user = get_user(query.from_user.id)
            self.init_user_crypto_data(user)

            # 보유 코인 계산
            crypto_coins = user.get("crypto_coins", {})
            total_crypto_value = 0
            coin_lines = []

            for symbol, amount in crypto_coins.items():
                if amount > 0:
                    price = current_prices.get(symbol, 0)
                    value = int(amount * price)
                    total_crypto_value += value
                    change = price_changes.get(symbol, 0)
                    change_emoji = "📈" if change > 0 else "📉" if change < 0 else "➖"
                    coin_lines.append(f"├── {symbol}: {amount:.1f}개 ({value:,}골드) {change_emoji}{change:+.1f}%")

            if not coin_lines:
                coin_lines.append("└── 보유 코인 없음")
            else:
                coin_lines[-1] = coin_lines[-1].replace("├──", "└──")

            # 선물 포지션 (간단히)
            positions = user.get("crypto_positions", [])
            active_positions = len([p for p in positions if p.get("status") == "active"])

            text = (
                f"📊 <b>내 포트폴리오</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"💰 거래 잔고: {user.get('coin', 0):,}골드\n"
                f"\n🪙 보유 코인:\n"
                + "\n".join(coin_lines) +
                f"\n└── 총 평가: {total_crypto_value:,}골드\n"
                f"\n⚡ 선물 포지션: {active_positions}개 활성\n"
            )

            kb = [
                [InlineKeyboardButton("📊 상세보기", callback_data=prefix_callback(user["id"], "crypto_portfolio_detail"))],
                [InlineKeyboardButton("⬅️ 뒤로", callback_data=prefix_callback(user["id"], "crypto_back"))]
            ]

            await query.edit_message_text(text, reply_markup=InlineKeyboardMarkup(kb), parse_mode="HTML")

        except Exception as e:
            print(f"포트폴리오 표시 오류: {e}")
            await query.answer("❗ 오류가 발생했습니다.", show_alert=True)

    async def handle_crypto_back(self, query, context):
        """메인 화면으로 돌아가기"""
        try:
            from fishing import get_user

            user = get_user(query.from_user.id)
            text = self.build_crypto_main_text(user)
            keyboard = self.build_crypto_main_keyboard(user["id"])

            await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")

        except Exception as e:
            print(f"메인 화면 돌아가기 오류: {e}")
            await query.answer("❗ 오류가 발생했습니다.", show_alert=True)

    async def handle_crypto_trade_confirm(self, query, context, command):
        """거래 확인 처리"""
        try:
            from fishing import get_user, save_user, get_db_connection

            trade_id = command.replace("crypto_trade_confirm_", "")
            trade_data = pending_crypto_trades.get(trade_id)

            if not trade_data:
                await query.answer("⚠️ 거래 정보가 만료되었습니다.", show_alert=True)
                return

            user = get_user(query.from_user.id)
            
            if trade_data["type"] == "buy":
                # 잔액 확인
                if user.get("coin", 0) < trade_data["total_needed"]:
                    await query.answer("❗ 골드가 부족합니다.", show_alert=True)
                    return

                # 매수 처리
                user["coin"] -= trade_data["total_needed"]
                user["crypto_coins"][trade_data["symbol"]] += trade_data["amount"]
                
                result_text = (
                    f"✅ <b>매수 완료!</b>\n"
                    f"🪙 {CRYPTO_COINS[trade_data['symbol']]['name']} {trade_data['amount']}개 구매\n"
                    f"💰 지불: {trade_data['total_needed']:,}골드"
                )

            else:  # sell
                # 매도 처리
                user["crypto_coins"][trade_data["symbol"]] -= trade_data["amount"]
                user["coin"] += trade_data["total_receive"]
                
                result_text = (
                    f"✅ <b>매도 완료!</b>\n"
                    f"🪙 {CRYPTO_COINS[trade_data['symbol']]['name']} {trade_data['amount']}개 판매\n"
                    f"💰 받음: {trade_data['total_receive']:,}골드"
                )

            save_user(user["id"])
            
            # 거래 내역 저장
            with get_db_connection() as conn:
                c = conn.cursor()
                c.execute('''
                    INSERT INTO crypto_trades (user_id, trade_type, coin_name, amount, price, fee)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (user["id"], trade_data["type"], trade_data["symbol"], 
                     trade_data["amount"], trade_data["price"], trade_data["fee"]))
                conn.commit()

            del pending_crypto_trades[trade_id]
            await query.edit_message_text(result_text, parse_mode="HTML")

        except Exception as e:
            print(f"거래 확인 처리 오류: {e}")
            await query.answer("❗ 거래 처리 중 오류가 발생했습니다.", show_alert=True)

    async def handle_crypto_trade_cancel(self, query, context, command):
        """거래 취소 처리"""
        try:
            trade_id = command.replace("crypto_trade_cancel_", "")
            if trade_id in pending_crypto_trades:
                del pending_crypto_trades[trade_id]
            
            await query.edit_message_text("❌ 거래가 취소되었습니다.")

        except Exception as e:
            print(f"거래 취소 처리 오류: {e}")
            await query.answer("❗ 처리 중 오류가 발생했습니다.", show_alert=True)

    # =============================================================================
    # 핸들러 등록
    # =============================================================================

    def register_handlers(self, application):
        """암호화폐 명령어 핸들러 등록"""
        try:
            # 현물 거래 명령어
            application.add_handler(MessageHandler(
                filters.Regex(r"^/코인$"),
                self.crypto_main_command,
                block=False
            ), group=1)

            application.add_handler(MessageHandler(
                filters.Regex(r"^/코인매수\s+.+"),
                self.crypto_buy_command,
                block=False
            ), group=1)

            application.add_handler(MessageHandler(
                filters.Regex(r"^/코인매도\s+.+"),
                self.crypto_sell_command,
                block=False
            ), group=1)

            # 관리자 명령어
            application.add_handler(MessageHandler(
                filters.Regex(r"^/상승\s+.+"),
                self.admin_price_up_command,
                block=False
            ), group=1)

            application.add_handler(MessageHandler(
                filters.Regex(r"^/하락\s+.+"),
                self.admin_price_down_command,
                block=False
            ), group=1)

            # 콜백 핸들러
            application.add_handler(CallbackQueryHandler(
                self.crypto_callback_handler,
                pattern=r".*crypto_.*"
            ), group=1)

            print("✅ 암호화폐 핸들러 등록 완료")

        except Exception as e:
            print(f"❌ 암호화폐 핸들러 등록 오류: {e}")

    def setup_price_engine(self, application):
        """가격 엔진 및 주기적 작업 설정"""
        try:
            job_queue = application.job_queue

            # 1분마다 가격 업데이트
            job_queue.run_repeating(
                self.update_prices,
                interval=60,  # 60초
                first=10,     # 봇 시작 10초 후부터
                name="crypto_price_update"
            )

            # 1분마다 강제청산 체크
            job_queue.run_repeating(
                self.check_liquidations,
                interval=60,  # 60초
                first=15,     # 봇 시작 15초 후부터
                name="crypto_liquidation_check"
            )

            print("✅ 암호화폐 가격 엔진 설정 완료")

        except Exception as e:
            print(f"❌ 암호화폐 가격 엔진 설정 오류: {e}")

# =============================================================================
# 모듈 진입점 및 초기화
# =============================================================================

def create_crypto_bot(shared_users, shared_db_file, shared_admins):
    """암호화폐 봇 인스턴스 생성 및 초기화"""
    try:
        crypto_bot = CryptoTradingBot(shared_users, shared_db_file, shared_admins)
        crypto_bot.init_crypto_db()
        print("🪙 암호화폐 거래 모듈 초기화 완료")
        return crypto_bot
    except Exception as e:
        print(f"❌ 암호화폐 모듈 초기화 오류: {e}")
        return None

# =============================================================================
# 디버그 및 유틸리티 함수들
# =============================================================================

def get_crypto_stats():
    """암호화폐 모듈 통계 반환"""
    return {
        "current_prices": current_prices.copy(),
        "price_changes": price_changes.copy(),
        "pending_trades": len(pending_crypto_trades),
        "pending_futures": len(pending_futures_trades),
        "admin_manipulations": len(admin_price_manipulation)
    }

def reset_crypto_data():
    """암호화폐 데이터 초기화 (디버그용)"""
    global current_prices, price_changes, admin_price_manipulation
    global pending_crypto_trades, pending_futures_trades

    current_prices.clear()
    price_changes.clear()
    admin_price_manipulation.clear()
    pending_crypto_trades.clear()
    pending_futures_trades.clear()

    # 초기 가격 설정
    for symbol, data in CRYPTO_COINS.items():
        current_prices[symbol] = data["initial_price"]
        price_changes[symbol] = 0.0

    print("🔄 암호화폐 데이터 초기화 완료")

if __name__ == "__main__":
    print("🪙 NAGSI 암호화폐 거래 모듈")
    print("이 모듈은 fishing.py에서 import되어 사용됩니다.")
    print("직접 실행하지 마세요!")
