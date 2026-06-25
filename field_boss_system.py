#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 필드보스 시스템 (완전 독립형)
fishing9.py에서 import만 하면 모든 기능이 자동으로 추가되는 완전히 독립적인 모듈
"""

import asyncio
import random
import datetime
import sqlite3
import json
import time
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# =============================================================================
# 글로벌 데이터
# =============================================================================

# 필드보스 관련 데이터
boss_templates = {}  # 관리자가 추가한 보스 템플릿들
active_field_bosses = {}  # 현재 활성화된 필드보스들 {chat_id: boss_data}
boss_participants = {}  # 보스별 참여자 목록 {chat_id: {user_id: damage}}

# 모듈 참조용 변수들 (initialize에서 설정됨)
shared_users = None
shared_db_file = None
shared_admins = None
shared_application = None

# =============================================================================
# 데이터베이스 관련 함수
# =============================================================================

def get_db_connection():
    """데이터베이스 연결 (기존 fishing.py와 동일한 방식)"""
    return sqlite3.connect(shared_db_file)

def init_field_boss_db():
    """필드보스 시스템 데이터베이스 테이블 초기화"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            
            # 기존 테이블들 삭제하고 새로 생성 (구조 변경 대응)
            c.execute("DROP TABLE IF EXISTS boss_templates")
            c.execute("DROP TABLE IF EXISTS field_boss_battles")
            c.execute("DROP TABLE IF EXISTS boss_attack_logs")
            
            # 보스 템플릿 테이블 새로 생성
            c.execute('''
                CREATE TABLE boss_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    grade TEXT NOT NULL DEFAULT '일반',
                    name TEXT NOT NULL,
                    max_hp INTEGER NOT NULL,
                    reward_gold INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            print("  ✓ boss_templates 테이블 생성 완료")
            
            # 필드보스 전투 기록 테이블 새로 생성
            c.execute('''
                CREATE TABLE field_boss_battles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    boss_name TEXT NOT NULL,
                    boss_grade TEXT NOT NULL,
                    boss_max_hp INTEGER NOT NULL,
                    total_participants INTEGER NOT NULL,
                    total_reward INTEGER NOT NULL,
                    battle_duration INTEGER NOT NULL,
                    completed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            print("  ✓ field_boss_battles 테이블 생성 완료")
            
            # 사용자별 보스 공격 기록 테이블 새로 생성
            c.execute('''
                CREATE TABLE boss_attack_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    boss_name TEXT NOT NULL,
                    damage_dealt INTEGER NOT NULL,
                    reward_received INTEGER NOT NULL,
                    attacked_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            print("  ✓ boss_attack_logs 테이블 생성 완료")
            
            # 인덱스 추가
            c.execute('CREATE INDEX IF NOT EXISTS idx_boss_templates_name ON boss_templates(name)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_field_boss_battles_chat ON field_boss_battles(chat_id)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_boss_attack_logs_user ON boss_attack_logs(user_id)')
            c.execute('CREATE INDEX IF NOT EXISTS idx_boss_attack_logs_chat ON boss_attack_logs(chat_id)')
            print("  ✓ 필드보스 시스템 인덱스 생성 완료")
            
            conn.commit()
            print("✅ 필드보스 시스템 데이터베이스 초기화 완료")
            
            # 기존 보스 템플릿 로드 (없으니까 생략)
            
    except Exception as e:
        print(f"❌ 필드보스 DB 초기화 오류: {e}")

def load_boss_templates():
    """데이터베이스에서 보스 템플릿 로드"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT grade, name, max_hp, reward_gold FROM boss_templates")
            rows = c.fetchall()
            
            boss_templates.clear()
            for grade, name, max_hp, reward_gold in rows:
                boss_id = f"{grade}_{name}"
                boss_templates[boss_id] = {
                    "grade": grade,
                    "name": name,
                    "max_hp": max_hp,
                    "reward_gold": reward_gold
                }
            
            if boss_templates:
                print(f"📋 보스 템플릿 {len(boss_templates)}개 로드 완료")
    
    except Exception as e:
        print(f"❌ 보스 템플릿 로드 오류: {e}")

def save_boss_template(grade, name, max_hp, reward_gold):
    """새 보스 템플릿을 데이터베이스에 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT INTO boss_templates (grade, name, max_hp, reward_gold)
                VALUES (?, ?, ?, ?)
            ''', (grade, name, max_hp, reward_gold))
            conn.commit()
            
            # 메모리에도 추가
            boss_id = f"{grade}_{name}"
            boss_templates[boss_id] = {
                "grade": grade,
                "name": name,
                "max_hp": max_hp,
                "reward_gold": reward_gold
            }
            return True
    
    except Exception as e:
        print(f"❌ 보스 템플릿 저장 오류: {e}")
        return False

# =============================================================================
# 필드보스 핵심 로직
# =============================================================================

def check_field_boss_spawn():
    """0.1% 확률로 필드보스 스폰 여부 결정"""
    return random.random() < 0.001  # 0.1%

def spawn_field_boss(chat_id):
    """해당 채팅방에 필드보스 생성"""
    try:
        # 이미 활성화된 보스가 있으면 생성하지 않음
        if chat_id in active_field_bosses:
            return None
        
        # 등록된 보스가 없으면 생성하지 않음
        if not boss_templates:
            return None
        
        # 랜덤 보스 선택
        boss_id = random.choice(list(boss_templates.keys()))
        template = boss_templates[boss_id]
        
        # 필드보스 데이터 생성
        boss_data = {
            "id": boss_id,
            "grade": template["grade"],
            "name": template["name"],
            "max_hp": template["max_hp"],
            "current_hp": template["max_hp"],
            "reward_gold": template["reward_gold"],
            "spawn_time": time.time(),
            "chat_id": chat_id,
            "participants": {},  # {user_id: damage}
            "warning_sent": False  # 25% 경고 메시지 발송 여부
        }
        
        # 활성화된 보스 목록에 추가
        active_field_bosses[chat_id] = boss_data
        boss_participants[chat_id] = {}
        
        return boss_data
        
    except Exception as e:
        print(f"❌ 필드보스 생성 오류: {e}")
        return None

def get_field_boss(chat_id):
    """해당 채팅방의 활성화된 필드보스 반환"""
    return active_field_bosses.get(chat_id)

def attack_field_boss(chat_id, user_id, damage):
    """필드보스 공격 처리"""
    try:
        boss = active_field_bosses.get(chat_id)
        if not boss:
            return False, "❗ 현재 활성화된 필드보스가 없습니다."
        
        # 이미 공격한 사용자인지 확인
        if user_id in boss["participants"]:
            return False, "❗ 이미 이 보스를 공격했습니다. 한 번만 공격 가능합니다."
        
        # 공격 처리
        boss["participants"][user_id] = damage
        boss["current_hp"] = max(0, boss["current_hp"] - damage)
        
        attack_result = {
            "damage": damage,
            "remaining_hp": boss["current_hp"],
            "max_hp": boss["max_hp"],
            "is_defeated": boss["current_hp"] <= 0
        }
        
        return True, attack_result
        
    except Exception as e:
        print(f"❌ 필드보스 공격 처리 오류: {e}")
        return False, "❗ 공격 처리 중 오류가 발생했습니다."

def complete_field_boss_battle(chat_id):
    """필드보스 전투 완료 처리 및 보상 지급"""
    try:
        boss = active_field_bosses.get(chat_id)
        if not boss:
            return []
        
        participants = boss["participants"]
        if not participants:
            # 참여자가 없으면 그냥 삭제
            del active_field_bosses[chat_id]
            if chat_id in boss_participants:
                del boss_participants[chat_id]
            return []
        
        # 참여자별 보상 계산
        total_reward = boss["reward_gold"]
        participants_count = len(participants)
        reward_per_user = total_reward // participants_count
        
        rewards = []
        
        # 각 참여자에게 보상 지급
        for user_id, damage in participants.items():
            if user_id in shared_users:
                user = shared_users[user_id]
                user["coin"] = user.get("coin", 0) + reward_per_user
                
                rewards.append({
                    "user_id": user_id,
                    "damage": damage,
                    "reward": reward_per_user
                })
                
                # 공격 로그 저장
                save_attack_log(user_id, chat_id, boss["name"], damage, reward_per_user)
        
        # 전투 기록 저장
        battle_duration = int(time.time() - boss["spawn_time"])
        save_battle_record(chat_id, boss, participants_count, total_reward, battle_duration)
        
        # 활성화된 보스 목록에서 제거
        del active_field_bosses[chat_id]
        if chat_id in boss_participants:
            del boss_participants[chat_id]
        
        return rewards
        
    except Exception as e:
        print(f"❌ 필드보스 전투 완료 처리 오류: {e}")
        return []

def save_attack_log(user_id, chat_id, boss_name, damage, reward):
    """사용자 공격 로그 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT INTO boss_attack_logs (user_id, chat_id, boss_name, damage_dealt, reward_received)
                VALUES (?, ?, ?, ?, ?)
            ''', (user_id, chat_id, boss_name, damage, reward))
            conn.commit()
    except Exception as e:
        print(f"❌ 공격 로그 저장 오류: {e}")

def save_battle_record(chat_id, boss, participants_count, total_reward, duration):
    """전투 기록 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute('''
                INSERT INTO field_boss_battles (chat_id, boss_name, boss_grade, boss_max_hp, 
                                              total_participants, total_reward, battle_duration)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (chat_id, boss["name"], boss["grade"], boss["max_hp"], 
                  participants_count, total_reward, duration))
            conn.commit()
    except Exception as e:
        print(f"❌ 전투 기록 저장 오류: {e}")

# =============================================================================
# 명령어 핸들러들
# =============================================================================

async def boss_add_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/보스추가 명령어 - 관리자 전용"""
    try:
        # 관리자 권한 확인
        if update.effective_user.id not in shared_admins:
            await update.message.reply_text("⛔ 권한이 없습니다.")
            return
        
        # 명령어 파싱: /보스추가 등급 이름 체력 금액
        args = update.message.text.split()[1:]  # 첫 번째 요소(/보스추가) 제외
        
        if len(args) < 4:
            await update.message.reply_text(
                "⚠️ 사용법: /보스추가 <등급> <이름> <체력> <금액>\n"
                "예: /보스추가 전설 바다의왕 50000 1000000"
            )
            return
        
        grade = args[0]
        name = args[1]
        
        try:
            max_hp = int(args[2])
            reward_gold = int(args[3])
            
            if max_hp <= 0 or reward_gold <= 0:
                raise ValueError()
                
        except ValueError:
            await update.message.reply_text("⚠️ 체력과 금액은 양수로 입력해주세요.")
            return
        
        # 중복 이름 확인
        boss_id = f"{grade}_{name}"
        if boss_id in boss_templates:
            await update.message.reply_text("⚠️ 이미 같은 등급의 같은 이름 보스가 존재합니다.")
            return
        
        # 보스 템플릿 저장
        if save_boss_template(grade, name, max_hp, reward_gold):
            await update.message.reply_text(
                f"✅ 필드보스가 추가되었습니다!\n\n"
                f"📊 보스 정보:\n"
                f"🏷️ 등급: {grade}\n"
                f"📛 이름: {name}\n"
                f"❤️ 체력: {max_hp:,}\n"
                f"💰 보상: {reward_gold:,}골드"
            )
        else:
            await update.message.reply_text("❗ 보스 추가 중 오류가 발생했습니다.")
    
    except Exception as e:
        print(f"보스 추가 명령어 오류: {e}")
        await update.message.reply_text("❗ 명령어 처리 중 오류가 발생했습니다.")

async def boss_list_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/보스리스트 명령어"""
    try:
        if not boss_templates:
            await update.message.reply_text("📋 등록된 보스가 없습니다.")
            return
        
        lines = ["📋 <b>등록된 필드보스 목록</b>", "━━━━━━━━━━━━━━━━━━━━━━━━━"]
        
        # 등급별로 그룹화
        bosses_by_grade = {}
        for boss_id, boss in boss_templates.items():
            grade = boss["grade"]
            if grade not in bosses_by_grade:
                bosses_by_grade[grade] = []
            bosses_by_grade[grade].append(boss)
        
        for grade, bosses in bosses_by_grade.items():
            lines.append(f"\n🏷️ <b>{grade} 등급</b>")
            for boss in bosses:
                lines.append(
                    f"├─ 📛 {boss['name']}\n"
                    f"│   ❤️ 체력: {boss['max_hp']:,}\n"
                    f"│   💰 보상: {boss['reward_gold']:,}골드"
                )
        
        lines.append(f"\n📊 총 {len(boss_templates)}개의 보스가 등록되어 있습니다.")
        
        text = "\n".join(lines)
        await update.message.reply_text(text, parse_mode="HTML")
    
    except Exception as e:
        print(f"보스 리스트 명령어 오류: {e}")
        await update.message.reply_text("❗ 명령어 처리 중 오류가 발생했습니다.")

async def boss_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/보스 명령어 - 필드보스/월드보스 선택"""
    try:
        # 그룹 채팅에서만 작동
        if update.effective_chat.type == "private":
            await update.message.reply_text("❗ 이 명령어는 그룹 채팅에서만 사용할 수 있습니다.")
            return
        
        user_id = update.effective_user.id
        chat_id = update.effective_chat.id
        
        # 콜백 데이터를 위한 prefix 함수 (기존 fishing.py에서 가져옴)
        def prefix_callback(user_id, data):
            return f"{user_id}_{data}"
        
        # 키보드 생성
        keyboard = [
            [InlineKeyboardButton("🔥 필드보스", callback_data=prefix_callback(user_id, "field_boss_info"))],
            [InlineKeyboardButton("🌍 월드보스", callback_data=prefix_callback(user_id, "world_boss_info"))]
        ]
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await update.message.reply_text(
            "⚔️ <b>보스 정보</b>\n\n"
            "확인하고 싶은 보스 유형을 선택하세요:",
            reply_markup=reply_markup,
            parse_mode="HTML"
        )
    
    except Exception as e:
        print(f"보스 명령어 오류: {e}")
        await update.message.reply_text("❗ 명령어 처리 중 오류가 발생했습니다.")

# =============================================================================
# 콜백 핸들러들
# =============================================================================

async def handle_field_boss_info(query, user_id, chat_id):
    """필드보스 정보 표시 및 공격 버튼 제공"""
    try:
        boss = get_field_boss(chat_id)
        
        if not boss:
            await query.edit_message_text(
                "❌ <b>필드보스 없음</b>\n\n"
                "현재 이 그룹에는 출현한 필드보스가 없습니다.\n"
                "낚시를 계속하시면 0.1% 확률로 필드보스가 출현할 수 있습니다!",
                parse_mode="HTML"
            )
            return
        
        # 콜백 데이터를 위한 prefix 함수
        def prefix_callback(user_id, data):
            return f"{user_id}_{data}"
        
        # 보스 정보 텍스트 생성
        hp_percentage = (boss["current_hp"] / boss["max_hp"]) * 100
        hp_bar = create_hp_bar(hp_percentage)
        
        participants_count = len(boss["participants"])
        elapsed_time = int(time.time() - boss["spawn_time"])
        remaining_time = max(0, 14400 - elapsed_time)  # 4시간 = 14400초
        
        hours = remaining_time // 3600
        minutes = (remaining_time % 3600) // 60
        
        text = (
            f"🔥 <b>필드보스 출현!</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🏷️ 등급: {boss['grade']}\n"
            f"📛 이름: {boss['name']}\n"
            f"❤️ 체력: {boss['current_hp']:,} / {boss['max_hp']:,}\n"
            f"{hp_bar}\n"
            f"👥 참여자: {participants_count}명\n"
            f"💰 총 보상: {boss['reward_gold']:,}골드\n"
            f"💵 개인 보상: {boss['reward_gold'] // max(1, participants_count):,}골드 (예상)\n"
            f"⏰ 남은 시간: {hours}시간 {minutes}분"
        )
        
        # 키보드 생성 (이미 공격했는지 확인)
        keyboard = []
        if user_id not in boss["participants"]:
            keyboard.append([InlineKeyboardButton("⚔️ 공격하기", callback_data=prefix_callback(user_id, "attack_field_boss"))])
        else:
            damage_dealt = boss["participants"][user_id]
            keyboard.append([InlineKeyboardButton(f"✅ 공격 완료 ({damage_dealt} 데미지)", callback_data=prefix_callback(user_id, "already_attacked"))])
        
        keyboard.append([InlineKeyboardButton("🔄 정보 새로고침", callback_data=prefix_callback(user_id, "field_boss_info"))])
        
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await query.edit_message_text(text, reply_markup=reply_markup, parse_mode="HTML")
    
    except Exception as e:
        print(f"필드보스 정보 표시 오류: {e}")
        await query.answer("❗ 오류가 발생했습니다.", show_alert=True)

async def handle_attack_field_boss(query, user_id, chat_id):
    """필드보스 공격 처리"""
    try:
        # 사용자 데이터 가져오기
        if user_id not in shared_users:
            await query.answer("❗ 사용자 정보를 찾을 수 없습니다.", show_alert=True)
            return
        
        user = shared_users[user_id]
        
        # 펫 공격력 계산 (기존 fishing.py 함수 사용)
        pet_equipped = user.get("pet_equipped")
        if not pet_equipped:
            await query.answer("❗ 펫을 장착하고 있지 않습니다. /펫 명령어로 펫을 장착하세요.", show_alert=True)
            return
        
        # 펫 공격력 계산 (임시로 간단하게 구현)
        pet_attack = pet_equipped.get("attack", 10)
        pet_level = pet_equipped.get("level", 1)
        damage = pet_attack * pet_level
        
        # 보스 공격
        success, result = attack_field_boss(chat_id, user_id, damage)
        
        if not success:
            await query.answer(result, show_alert=True)
            return
        
        # 공격 성공 메시지
        if result["is_defeated"]:
            # 보스 처치 완료
            rewards = complete_field_boss_battle(chat_id)
            
            # 처치 완료 메시지 생성
            reward_lines = []
            for reward_info in rewards:
                if reward_info["user_id"] in shared_users:
                    username = shared_users[reward_info["user_id"]].get("username", "Unknown")
                    reward_lines.append(f"• {username}: {reward_info['damage']} 데미지 → {reward_info['reward']:,}골드")
            
            completion_text = (
                f"🎉 <b>필드보스 처치 완료!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"⚔️ 마지막 공격: {damage} 데미지\n"
                f"👥 총 참여자: {len(rewards)}명\n"
                f"💰 총 보상: {result.get('total_reward', 0):,}골드\n\n"
                f"🏆 <b>참여자 보상:</b>\n" + "\n".join(reward_lines)
            )
            
            await query.edit_message_text(completion_text, parse_mode="HTML")
            
            # 그룹에 완료 알림 메시지 전송
            await shared_application.bot.send_message(
                chat_id=chat_id,
                text=f"🎉 필드보스가 처치되었습니다! 참여자 {len(rewards)}명이 보상을 받았습니다.",
                parse_mode="HTML"
            )
        else:
            # 공격 성공, 보스 아직 살아있음
            await query.answer(f"⚔️ {damage} 데미지를 입혔습니다!", show_alert=True)
            
            # 정보 새로고침
            await handle_field_boss_info(query, user_id, chat_id)
            
            # 25% 이하 경고 메시지
            boss = active_field_bosses.get(chat_id)
            if boss and not boss["warning_sent"]:
                hp_percentage = (boss["current_hp"] / boss["max_hp"]) * 100
                if hp_percentage <= 25:
                    boss["warning_sent"] = True
                    await shared_application.bot.send_message(
                        chat_id=chat_id,
                        text="⚠️ 필드보스가 위험해 보입니다! 체력이 25% 이하로 떨어졌습니다!",
                        parse_mode="HTML"
                    )
    
    except Exception as e:
        print(f"필드보스 공격 처리 오류: {e}")
        await query.answer("❗ 공격 처리 중 오류가 발생했습니다.", show_alert=True)

def create_hp_bar(percentage):
    """체력 바 생성"""
    bar_length = 10
    filled = int((percentage / 100) * bar_length)
    empty = bar_length - filled
    
    if percentage > 75:
        bar_char = "🟩"
    elif percentage > 50:
        bar_char = "🟨"
    elif percentage > 25:
        bar_char = "🟧"
    else:
        bar_char = "🟥"
    
    bar = bar_char * filled + "⬜" * empty
    return f"{bar} {percentage:.1f}%"

# =============================================================================
# 낚시 훅 및 주기적 작업
# =============================================================================

def hook_fishing_command():
    """낚시 명령어에 필드보스 스폰 로직 추가"""
    # 이 함수는 기존 fishing.py의 낚시 함수에서 호출될 예정
    pass

async def fishing_hook(chat_id, user_id):
    """낚시 실행 시 호출되는 훅 함수 (그룹 채팅 전용)"""
    try:
        # 개인 채팅이면 무시
        if not isinstance(chat_id, int) or chat_id > 0:
            return None
        
        # 이미 활성화된 보스가 있으면 스폰하지 않음
        if chat_id in active_field_bosses:
            return None
        
        # 0.1% 확률로 보스 스폰
        if check_field_boss_spawn():
            boss = spawn_field_boss(chat_id)
            if boss:
                # 보스 출현 알림 메시지 반환
                return (
                    f"🔥 <b>필드보스 등장!</b>\n\n"
                    f"🏷️ {boss['grade']} 등급 보스 <b>{boss['name']}</b>이(가) 나타났습니다!\n"
                    f"❤️ 체력: {boss['max_hp']:,}\n"
                    f"💰 보상: {boss['reward_gold']:,}골드\n"
                    f"⏰ 제한시간: 4시간\n\n"
                    f"⚔️ /보스 명령어로 도전하세요!"
                )
        
        return None
    
    except Exception as e:
        print(f"낚시 훅 오류: {e}")
        return None

async def cleanup_expired_bosses(context: ContextTypes.DEFAULT_TYPE):
    """만료된 필드보스 정리 (4시간 후 자동 삭제)"""
    try:
        current_time = time.time()
        expired_chats = []
        
        for chat_id, boss in active_field_bosses.items():
            # 4시간(14400초) 경과 확인
            if current_time - boss["spawn_time"] >= 14400:
                expired_chats.append(chat_id)
        
        # 만료된 보스들 처리
        for chat_id in expired_chats:
            boss = active_field_bosses[chat_id]
            
            # 참여자가 있으면 보상 지급
            if boss["participants"]:
                rewards = complete_field_boss_battle(chat_id)
                
                # 시간 만료 메시지 전송
                if rewards:
                    await shared_application.bot.send_message(
                        chat_id=chat_id,
                        text=(
                            f"⏰ <b>필드보스 시간 만료!</b>\n\n"
                            f"🏷️ {boss['grade']} 등급 {boss['name']}이(가) 사라졌습니다.\n"
                            f"👥 참여자 {len(rewards)}명이 보상을 받았습니다."
                        ),
                        parse_mode="HTML"
                    )
                else:
                    await shared_application.bot.send_message(
                        chat_id=chat_id,
                        text=f"⏰ 필드보스 {boss['name']}이(가) 시간 만료로 사라졌습니다.",
                        parse_mode="HTML"
                    )
            else:
                # 참여자가 없으면 그냥 삭제
                del active_field_bosses[chat_id]
                if chat_id in boss_participants:
                    del boss_participants[chat_id]
                
                await shared_application.bot.send_message(
                    chat_id=chat_id,
                    text=f"⏰ 필드보스 {boss['name']}이(가) 아무도 도전하지 않아 사라졌습니다.",
                    parse_mode="HTML"
                )
        
        if expired_chats:
            print(f"🧹 만료된 필드보스 {len(expired_chats)}개 정리 완료")
    
    except Exception as e:
        print(f"❌ 필드보스 정리 작업 오류: {e}")

# =============================================================================
# 핸들러 등록 및 초기화
# =============================================================================

def register_field_boss_handlers(application):
    """필드보스 시스템 핸들러 등록"""
    try:
        # 명령어 핸들러들
        application.add_handler(MessageHandler(
            filters.Regex(r"^/보스추가\s+.+") & filters.ChatType.GROUPS,
            boss_add_command
        ), group=1)
        
        application.add_handler(MessageHandler(
            filters.Regex(r"^/보스리스트$"),
            boss_list_command
        ), group=1)
        
        application.add_handler(MessageHandler(
            filters.Regex(r"^/보스$") & filters.ChatType.GROUPS,
            boss_command
        ), group=1)
        
        # 콜백 핸들러
        application.add_handler(CallbackQueryHandler(
            handle_field_boss_callbacks,
            pattern=r"^\d+_(field_boss_info|attack_field_boss|already_attacked)$"
        ), group=1)
        
        print("✅ 필드보스 시스템 핸들러 등록 완료")
    
    except Exception as e:
        print(f"❌ 필드보스 핸들러 등록 오류: {e}")

async def handle_field_boss_callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """필드보스 관련 콜백 처리"""
    try:
        query = update.callback_query
        await query.answer()
        
        # 콜백 데이터 파싱
        data = query.data
        parts = data.split("_", 1)
        user_id = int(parts[0])
        command = parts[1]
        
        # 권한 확인 (자신의 버튼만 누를 수 있음)
        if query.from_user.id != user_id:
            await query.answer("❗ 다른 사용자의 버튼은 누를 수 없습니다.", show_alert=True)
            return
        
        chat_id = query.message.chat.id
        
        # 명령어별 처리
        if command == "field_boss_info":
            await handle_field_boss_info(query, user_id, chat_id)
        elif command == "attack_field_boss":
            await handle_attack_field_boss(query, user_id, chat_id)
        elif command == "already_attacked":
            await query.answer("이미 이 보스를 공격했습니다.", show_alert=True)
    
    except Exception as e:
        print(f"필드보스 콜백 처리 오류: {e}")
        await query.answer("❗ 오류가 발생했습니다.", show_alert=True)

def setup_field_boss_jobs(application):
    """필드보스 관련 주기적 작업 설정"""
    try:
        job_queue = application.job_queue
        
        # 30분마다 만료된 보스 정리
        job_queue.run_repeating(
            cleanup_expired_bosses,
            interval=1800,  # 30분
            first=60,       # 봇 시작 1분 후부터
            name="field_boss_cleanup"
        )
        
        print("✅ 필드보스 주기적 작업 설정 완료")
    
    except Exception as e:
        print(f"❌ 필드보스 주기적 작업 설정 오류: {e}")

def initialize(users, db_file, admins, application):
    """필드보스 시스템 초기화 함수 (fishing9.py에서 호출)"""
    global shared_users, shared_db_file, shared_admins, shared_application
    
    try:
        # 공유 변수 설정
        shared_users = users
        shared_db_file = db_file
        shared_admins = admins
        shared_application = application
        
        # 데이터베이스 초기화
        init_field_boss_db()
        
        # 핸들러 등록
        register_field_boss_handlers(application)
        
        # 주기적 작업 설정
        setup_field_boss_jobs(application)
        
        print("🔥 필드보스 시스템 초기화 완료")
        
        # 낚시 훅을 위한 함수 반환
        return {
            "fishing_hook": fishing_hook,  # 낚시 시 호출할 함수
            "get_active_bosses": lambda: active_field_bosses.copy(),  # 현재 활성 보스 목록
            "get_boss_templates": lambda: boss_templates.copy()  # 보스 템플릿 목록
        }
    
    except Exception as e:
        print(f"❌ 필드보스 시스템 초기화 오류: {e}")
        return None

# =============================================================================
# 모듈 진입점
# =============================================================================

if __name__ == "__main__":
    print("🔥 NAGSI 필드보스 시스템")
    print("이 모듈은 fishing9.py에서 import되어 사용됩니다.")
    print("직접 실행하지 마세요!")
