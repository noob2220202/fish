# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 데이터베이스 관리 및 사용자 데이터 CRUD.
fishing9.py 의 기존 "파트 2/9" 섹션에서 분리됨.

암호화폐 관련 테이블/함수는 fishing_crypto.py 로 분리되었다. init_db() 는
자기 자신의 테이블만 생성하고, 암호화폐 DB 초기화는 main()에서
init_db() 호출 직후 fishing_crypto.init_crypto_db() / init_crypto_price_data()
를 순서대로 호출하는 식으로 동일한 순서를 유지한다 (순환 임포트 방지).

field_bosses / world_bosses 테이블을 조회하던 get_field_boss_info /
get_world_boss_info / attack_field_boss / attack_world_boss 는 해당 테이블이
init_db() 에서 생성된 적이 없고 호출하는 곳도 없는 죽은 코드였으므로
삭제했다. 필드보스/월드보스 기능은 별도의 field_boss_system.py 모듈이
자체 테이블(field_boss_battles)과 인메모리 상태로 완전히 대체하고 있다.
"""

from contextlib import contextmanager
from typing import Optional, Dict, List, Tuple, Any
import sqlite3
import json
import datetime

import fishing_config as config
import fishing_state as state


@contextmanager
def get_db_connection():
    """UTF-8을 안전하게 지원하는 데이터베이스 연결"""
    conn = None
    try:
        conn = sqlite3.connect(config.DB_FILE, check_same_thread=False)
        conn.execute("PRAGMA encoding = 'UTF-8'")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        conn.isolation_level = None
        yield conn
    except sqlite3.Error as e:
        if conn:
            conn.rollback()
        print(f"데이터베이스 연결 오류: {e}")
        raise
    finally:
        if conn:
            conn.close()


# =============================================================================
# 데이터베이스 초기화 (트랜잭션 일관성 적용)
# =============================================================================

def init_db():
    """데이터베이스 초기화 - 트랜잭션으로 원자성 보장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                c.execute("SELECT name FROM sqlite_master WHERE type='table'")
                existing_tables = [row[0] for row in c.fetchall()]

                if 'chat_settings' not in existing_tables:
                    c.execute('''
                        CREATE TABLE chat_settings (
                            chat_id INTEGER PRIMARY KEY,
                            approved INTEGER DEFAULT 0
                        )
                    ''')
                    print("✅ chat_settings 테이블 생성 완료")

                if 'users' not in existing_tables:
                    c.execute('''
                        CREATE TABLE users (
                            user_id INTEGER PRIMARY KEY,
                            data TEXT
                        )
                    ''')
                    print("✅ users 테이블 생성 완료")

                if 'pvp_history' not in existing_tables:
                    c.execute('''
                        CREATE TABLE pvp_history (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            attacker_id INTEGER NOT NULL,
                            defender_id INTEGER NOT NULL,
                            winner_id INTEGER,
                            battle_data TEXT,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    print("✅ pvp_history 테이블 생성 완료")

                if 'transfer_history' not in existing_tables:
                    c.execute('''
                        CREATE TABLE transfer_history (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            sender_id INTEGER NOT NULL,
                            receiver_id INTEGER NOT NULL,
                            amount INTEGER NOT NULL,
                            net_amount INTEGER NOT NULL,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    print("✅ transfer_history 테이블 생성 완료")

                if 'auction_items' not in existing_tables:
                    c.execute('''
                        CREATE TABLE auction_items (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            seller_id INTEGER NOT NULL,
                            item_type TEXT NOT NULL,
                            item_data TEXT NOT NULL,
                            price INTEGER NOT NULL,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            expires_at TIMESTAMP NOT NULL
                        )
                    ''')
                    c.execute('CREATE INDEX idx_auction_expires ON auction_items(expires_at)')
                    c.execute('CREATE INDEX idx_auction_seller ON auction_items(seller_id)')
                    print("✅ auction_items 테이블 및 인덱스 생성 완료")

                if 'auction_history' not in existing_tables:
                    c.execute('''
                        CREATE TABLE auction_history (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            seller_id INTEGER NOT NULL,
                            buyer_id INTEGER NOT NULL,
                            item_type TEXT NOT NULL,
                            item_data TEXT NOT NULL,
                            price INTEGER NOT NULL,
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    c.execute('CREATE INDEX idx_auction_history_seller ON auction_history(seller_id)')
                    c.execute('CREATE INDEX idx_auction_history_buyer ON auction_history(buyer_id)')
                    print("✅ auction_history 테이블 및 인덱스 생성 완료")

                # 사용자 활동 로그 테이블 (매크로 탐지용)
                if 'activity_log' not in existing_tables:
                    c.execute('''
                        CREATE TABLE activity_log (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            user_id INTEGER NOT NULL,
                            command_type TEXT NOT NULL,
                            timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_activity_user ON activity_log(user_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_activity_time ON activity_log(timestamp)')
                    print("✅ activity_log 테이블 생성 완료")

                # 광고 시스템 테이블들
                if 'advertisements' not in existing_tables:
                    c.execute('''
                        CREATE TABLE advertisements (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            name TEXT UNIQUE NOT NULL,
                            content TEXT NOT NULL,
                            total_views INTEGER DEFAULT 0,
                            daily_views INTEGER DEFAULT 0,
                            last_daily_reset TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            registered_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_ads_name ON advertisements(name)')
                    print("✅ advertisements 테이블 및 인덱스 생성 완료")

                # 광고 시청 기록 테이블
                if 'ad_views' not in existing_tables:
                    c.execute('''
                        CREATE TABLE ad_views (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            user_id INTEGER,
                            ad_name TEXT,
                            viewed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            reward_type TEXT,
                            reward_amount TEXT
                        )
                    ''')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_ad_views_user ON ad_views(user_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_ad_views_time ON ad_views(viewed_at)')
                    print("✅ ad_views 테이블 및 인덱스 생성 완료")

                # 초신성 펫 소유권 추적 테이블
                if 'supernova_owners' not in existing_tables:
                    c.execute('''
                        CREATE TABLE supernova_owners (
                            pet_name TEXT PRIMARY KEY,
                            owner_id INTEGER,
                            acquired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        )
                    ''')
                    for pet_name in config.supernova_pet_abilities.keys():
                        c.execute("INSERT INTO supernova_owners (pet_name, owner_id) VALUES (?, ?)", (pet_name, None))
                    print("✅ supernova_owners 테이블 생성 및 초기화 완료")

                # PVP 일일 전투 제한 추적 테이블
                if 'daily_pvp_limits' not in existing_tables:
                    c.execute('''
                        CREATE TABLE daily_pvp_limits (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            user_id INTEGER NOT NULL,
                            target_id INTEGER NOT NULL,
                            battle_date DATE NOT NULL,
                            battle_count INTEGER DEFAULT 1,
                            UNIQUE(user_id, target_id, battle_date)
                        )
                    ''')
                    c.execute('CREATE INDEX idx_daily_pvp_date ON daily_pvp_limits(battle_date)')
                    print("✅ daily_pvp_limits 테이블 및 인덱스 생성 완료")

                # 추가 인덱스 생성 (성능 최적화)
                try:
                    c.execute('CREATE INDEX IF NOT EXISTS idx_users_id ON users(user_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_pvp_attacker ON pvp_history(attacker_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_pvp_defender ON pvp_history(defender_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_transfer_sender ON transfer_history(sender_id)')
                    c.execute('CREATE INDEX IF NOT EXISTS idx_transfer_receiver ON transfer_history(receiver_id)')
                except sqlite3.Error as e:
                    print(f"인덱스 생성 중 오류 (무시 가능): {e}")

                c.execute("COMMIT")

                # 기존 사용자 데이터 마이그레이션 (별도 트랜잭션)
                migrate_existing_users(c, conn)

                # 초신성 펫 소유권 로드
                load_supernova_owners(c)

                print("✅ 데이터베이스 초기화 완료")
                return True

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"❌ 데이터베이스 초기화 오류: {e}")
        return False


def migrate_existing_users(cursor, conn):
    """기존 사용자 데이터를 안전하게 마이그레이션 - 트랜잭션 사용"""
    try:
        cursor.execute("BEGIN")

        cursor.execute("SELECT user_id, data FROM users")
        rows = cursor.fetchall()

        migrated_count = 0
        for user_id, data_str in rows:
            try:
                data = json.loads(data_str)
                updated = False

                # equipment 문자열을 dict로 변환 (기존 호환성 유지)
                if "equipment" in data and isinstance(data["equipment"], str):
                    data["equipment"] = {"rod": data["equipment"], "bait": None}
                    updated = True

                # 기존 pet 필드 제거 (충돌 방지)
                if "pet" in data:
                    del data["pet"]
                    updated = True

                new_fields = {
                    "baits_owned": [],
                    "pets_owned": [],
                    "pet_equipped": None,
                    "pvp_win": 0,
                    "pvp_lose": 0,
                    "pvp_count": 0,
                    "last_pvp_time": None,
                    "pet_equipment": {
                        "weapon": None,
                        "armor": None,
                        "accessory": None
                    },
                    "pet_equipment_inventory": {
                        "weapon": [],
                        "armor": [],
                        "accessory": []
                    },
                    "daily_pvp_log": {
                        "date": None,
                        "battles": {}
                    },
                    "auction_notifications": True,
                    "boss_fish_caught": {},
                    "special_items_used": {
                        "stat_reset": 0,
                        "winrate_reset": 0
                    },
                    "last_daily_bonus": None
                }

                for field, default_value in new_fields.items():
                    if field not in data:
                        data[field] = default_value
                        updated = True

                # rods_owned 필드 처리 (기존 장비 보존)
                if "rods_owned" not in data:
                    current_rod = "나무 낚싯대"
                    if isinstance(data.get("equipment"), dict):
                        current_rod = data["equipment"].get("rod", "나무 낚싯대")
                    elif isinstance(data.get("equipment"), str):
                        current_rod = data["equipment"]
                    data["rods_owned"] = [current_rod] if current_rod != "나무 낚싯대" else ["나무 낚싯대"]
                    updated = True

                if "equipment" not in data:
                    data["equipment"] = {"rod": "나무 낚싯대", "bait": None}
                    updated = True
                elif not isinstance(data["equipment"], dict):
                    data["equipment"] = {"rod": "나무 낚싯대", "bait": None}
                    updated = True

                if "나무 낚싯대" not in data.get("rods_owned", []):
                    data["rods_owned"].append("나무 낚싯대")
                    updated = True

                if updated:
                    cursor.execute("UPDATE users SET data=? WHERE user_id=?", (json.dumps(data), user_id))
                    migrated_count += 1

            except (json.JSONDecodeError, KeyError, TypeError) as e:
                print(f"사용자 {user_id} 데이터 마이그레이션 오류 (건너뜀): {e}")
                continue

        cursor.execute("COMMIT")
        print(f"✅ 기존 사용자 데이터 마이그레이션 완료 ({migrated_count}명 업데이트)")

    except Exception as e:
        cursor.execute("ROLLBACK")
        print(f"⚠️ 마이그레이션 중 오류 발생 (기존 데이터는 보존됨): {e}")


def load_supernova_owners(cursor):
    """초신성 펫 소유권 정보 로드"""
    try:
        cursor.execute("SELECT pet_name, owner_id FROM supernova_owners")
        rows = cursor.fetchall()
        for pet_name, owner_id in rows:
            state.supernova_pet_owners[pet_name] = owner_id
        print(f"✅ 초신성 펫 소유권 정보 로드 완료 ({len(rows)}개)")
    except Exception as e:
        print(f"⚠️ 초신성 펫 소유권 로드 오류: {e}")


def log_activity(user_id, command_type):
    """활동 로그 기록"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("INSERT INTO activity_log (user_id, command_type) VALUES (?, ?)",
                     (user_id, command_type))
            conn.commit()
    except Exception:
        pass  # 에러가 나도 게임 진행에 지장 없도록


# =============================================================================
# 채팅방 설정 관리 (트랜잭션 적용)
# =============================================================================

def get_chat_setting(chat_id: int) -> int:
    """채팅방 승인 상태 조회"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("SELECT approved FROM chat_settings WHERE chat_id = ?", (chat_id,))
            row = c.fetchone()

            if row is None:
                c.execute("INSERT INTO chat_settings (chat_id, approved) VALUES (?, ?)", (chat_id, 0))
                c.execute("COMMIT")
                return 0

            c.execute("COMMIT")
            return row[0]

    except Exception as e:
        print(f"채팅방 설정 조회 오류: {e}")
        return 0


def update_chat_setting(chat_id: int, value: int) -> bool:
    """채팅방 승인 상태 업데이트"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("UPDATE chat_settings SET approved = ? WHERE chat_id = ?", (value, chat_id))
            if c.rowcount == 0:
                c.execute("INSERT INTO chat_settings (chat_id, approved) VALUES (?, ?)", (chat_id, value))

            c.execute("COMMIT")
            return True

    except Exception as e:
        print(f"채팅방 설정 업데이트 오류: {e}")
        return False


def get_all_approved_chats() -> List[int]:
    """승인된 채팅방 목록 조회"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT chat_id FROM chat_settings WHERE approved = 1")
            rows = c.fetchall()
            return [row[0] for row in rows]
    except Exception as e:
        print(f"승인된 채팅방 목록 조회 오류: {e}")
        return []


def get_all_user_ids() -> List[int]:
    """등록된 전체 사용자(한 번이라도 봇과 상호작용한 유저) ID 목록 조회"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT user_id FROM users")
            rows = c.fetchall()
            return [row[0] for row in rows]
    except Exception as e:
        print(f"전체 사용자 ID 목록 조회 오류: {e}")
        return []


# =============================================================================
# 사용자 데이터 관리 (타입 안전성 강화)
# =============================================================================

def get_default_user_data(user_id: int, username: Optional[str] = None) -> Dict[str, Any]:
    """기본 사용자 데이터 반환 - 스키마 일관성 보장"""
    tag_str = f"@{username}" if username else "@NoUsername"
    return {
        "id": user_id,
        "tag": tag_str,
        "level": 1,
        "xp": 0,
        "coin": 0,
        "fishing_count": 0,
        "inventory": [],
        "equipment": {"rod": "나무 낚싯대", "bait": None},
        "last_fishing_time": None,
        "total_gold_earned": 0,
        "collection": set(),
        "custom_titles": set(),
        "equipped_title": None,
        "rods_owned": ["나무 낚싯대"],
        "baits_owned": [],
        "pets_owned": [],
        "pet_equipped": None,
        "pvp_win": 0,
        "pvp_lose": 0,
        "pvp_count": 0,
        "last_pvp_time": None,
        "pet_equipment": {
            "weapon": None,
            "armor": None,
            "accessory": None
        },
        "pet_equipment_inventory": {
            "weapon": [],
            "armor": [],
            "accessory": []
        },
        "daily_pvp_log": {
            "date": None,
            "battles": {}
        },
        "auction_notifications": True,
        "boss_fish_caught": {},
        "special_items_used": {
            "stat_reset": 0,
            "winrate_reset": 0
        },
        "last_daily_bonus": None
    }


def sync_equipped_pet(user_data: dict):
    """장착된 펫 동기화 (안전한 접근)"""
    try:
        eq = user_data.get("pet_equipped")
        if not eq or not isinstance(eq, dict):
            return

        pets_list = user_data.get("pets_owned", [])
        if not isinstance(pets_list, list):
            return

        for i, p in enumerate(pets_list):
            if (isinstance(p, dict) and
                p.get("name") == eq.get("name") and
                p.get("rarity") == eq.get("rarity")):
                user_data["pets_owned"][i] = eq
                return
    except Exception as e:
        print(f"펫 동기화 오류: {e}")


def save_user(user_id: int) -> bool:
    """사용자 데이터 저장 (트랜잭션 사용)"""
    try:
        if user_id not in state.users:
            print(f"⚠️ 사용자 {user_id}가 메모리에 없음")
            return False

        sync_equipped_pet(state.users[user_id])
        user_copy = state.users[user_id].copy()

        # set 타입을 list로 변환 (JSON 저장용)
        if isinstance(user_copy.get("collection"), set):
            user_copy["collection"] = list(user_copy["collection"])
        if isinstance(user_copy.get("custom_titles"), set):
            user_copy["custom_titles"] = list(user_copy["custom_titles"])

        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("UPDATE users SET data=? WHERE user_id=?", (json.dumps(user_copy), user_id))

            if c.rowcount == 0:
                c.execute("INSERT INTO users (user_id, data) VALUES (?, ?)", (user_id, json.dumps(user_copy)))

            c.execute("COMMIT")
            return True

    except Exception as e:
        print(f"사용자 {user_id} 저장 오류: {e}")
        return False


def level_up_pet(pet: dict) -> bool:
    """펫 레벨업 처리 (안전한 접근)"""
    try:
        if not isinstance(pet, dict):
            return False

        leveled = False
        current_level = pet.get("level", 1)
        current_xp = pet.get("xp", 0)

        while current_level < 200:
            required_xp = config.level_requirements.get(current_level + 1, float('inf'))
            if current_xp >= required_xp:
                current_level += 1
                pet["level"] = current_level
                pet["stat_points"] = pet.get("stat_points", 0) + 1
                leveled = True
            else:
                break

        return leveled
    except Exception as e:
        print(f"펫 레벨업 처리 오류: {e}")
        return False


def get_user(user_id: int, username: Optional[str] = None) -> Dict[str, Any]:
    """사용자 데이터 가져오기 (타입 안전성 강화)"""
    try:
        if user_id in state.users:
            return state.users[user_id]

        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT data FROM users WHERE user_id=?", (user_id,))
            row = c.fetchone()

            if row:
                try:
                    user_data = json.loads(row[0])
                except json.JSONDecodeError as e:
                    print(f"사용자 {user_id} 데이터 파싱 오류: {e}")
                    user_data = None

                if user_data:
                    if "collection" in user_data and isinstance(user_data["collection"], list):
                        user_data["collection"] = set(user_data["collection"])
                    else:
                        user_data["collection"] = set()

                    if "custom_titles" in user_data and isinstance(user_data["custom_titles"], list):
                        user_data["custom_titles"] = set(user_data["custom_titles"])
                    else:
                        user_data["custom_titles"] = set()

                    if isinstance(user_data.get("equipment"), str):
                        user_data["equipment"] = {"rod": user_data["equipment"], "bait": None}

                    default_data = get_default_user_data(user_id, username)
                    for key, default_value in default_data.items():
                        if key not in user_data:
                            user_data[key] = default_value

                    if "나무 낚싯대" not in user_data["rods_owned"]:
                        user_data["rods_owned"].append("나무 낚싯대")

                    if "pet" in user_data:
                        del user_data["pet"]

                    state.users[user_id] = user_data
                else:
                    user_data = None
            else:
                user_data = None

            if not user_data:
                user_data = get_default_user_data(user_id, username)
                state.users[user_id] = user_data

                save_data = {
                    **user_data,
                    "collection": list(user_data["collection"]),
                    "custom_titles": list(user_data["custom_titles"])
                }

                c.execute("BEGIN")
                c.execute("INSERT INTO users (user_id, data) VALUES (?, ?)",
                          (user_id, json.dumps(save_data)))
                c.execute("COMMIT")

            return state.users[user_id]

    except Exception as e:
        print(f"사용자 {user_id} 데이터 조회 오류: {e}")
        default_user = get_default_user_data(user_id, username)
        state.users[user_id] = default_user
        return default_user


def level_up(user: dict) -> bool:
    """사용자 레벨업 (안전한 접근)"""
    try:
        if not isinstance(user, dict):
            return False

        leveled = False
        current_level = user.get("level", 1)
        current_xp = user.get("xp", 0)

        while current_level < 200:
            required_xp = config.level_requirements.get(current_level + 1, float('inf'))
            if current_xp >= required_xp:
                current_level += 1
                user["level"] = current_level
                leveled = True
            else:
                break

        return leveled
    except Exception as e:
        print(f"사용자 레벨업 처리 오류: {e}")
        return False


# =============================================================================
# 경매장 관련 함수들 (트랜잭션 일관성 적용)
# =============================================================================

def save_auction_item(seller_id: int, item_type: str, item_data: dict, price: int) -> Optional[int]:
    """경매 아이템 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            expires_at = datetime.datetime.now() + datetime.timedelta(hours=24)

            c.execute("""
                INSERT INTO auction_items (seller_id, item_type, item_data, price, expires_at)
                VALUES (?, ?, ?, ?, ?)
            """, (seller_id, item_type, json.dumps(item_data), price, expires_at))

            auction_id = c.lastrowid
            c.execute("COMMIT")

            return auction_id

    except Exception as e:
        print(f"경매 아이템 저장 오류: {e}")
        return None


def get_auction_items(item_type: Optional[str] = None) -> List[Dict[str, Any]]:
    """경매 아이템 목록 조회 (전체 목록)"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            # 만료된 아이템 제거
            c.execute("DELETE FROM auction_items WHERE expires_at < ?", (datetime.datetime.now(),))

            if item_type:
                c.execute("""
                    SELECT id, seller_id, item_type, item_data, price, created_at, expires_at
                    FROM auction_items
                    WHERE item_type = ?
                    ORDER BY created_at DESC
                """, (item_type,))
            else:
                c.execute("""
                    SELECT id, seller_id, item_type, item_data, price, created_at, expires_at
                    FROM auction_items
                    ORDER BY created_at DESC
                """)

            rows = c.fetchall()
            c.execute("COMMIT")

            result = []
            for row in rows:
                try:
                    item_data = json.loads(row[3])
                    result.append({
                        "id": row[0],
                        "seller_id": row[1],
                        "item_type": row[2],
                        "item_data": item_data,
                        "price": row[4],
                        "created_at": row[5],
                        "expires_at": row[6]
                    })
                except json.JSONDecodeError as e:
                    print(f"경매 아이템 {row[0]} 데이터 파싱 오류: {e}")
                    continue

            return result

    except Exception as e:
        print(f"경매 아이템 조회 오류: {e}")
        return []


def buy_auction_item(auction_id: int, buyer_id: int) -> Tuple[bool, Any]:
    """경매 아이템 구매 - 올바른 컬럼명 사용"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()

            c.execute("BEGIN EXCLUSIVE")  # 배타적 잠금

            try:
                c.execute("""
                    SELECT seller_id, item_type, item_data, price
                    FROM auction_items
                    WHERE id = ? AND expires_at > ?
                """, (auction_id, datetime.datetime.now()))

                row = c.fetchone()
                if not row:
                    c.execute("ROLLBACK")
                    return False, "아이템을 찾을 수 없거나 만료되었습니다."

                seller_id, item_type, item_data_str, price = row

                try:
                    item_data = json.loads(item_data_str)
                except json.JSONDecodeError:
                    c.execute("ROLLBACK")
                    return False, "아이템 데이터가 손상되었습니다."

                if seller_id == buyer_id:
                    c.execute("ROLLBACK")
                    return False, "자신의 아이템은 구매할 수 없습니다."

                buyer = get_user(buyer_id)
                if buyer["coin"] < price:
                    c.execute("ROLLBACK")
                    return False, "코인이 부족합니다."

                # 판매자 정보를 DB에서 직접 조회 및 업데이트
                c.execute("SELECT data FROM users WHERE user_id = ?", (seller_id,))
                seller_row = c.fetchone()

                if seller_row:
                    try:
                        seller_data = json.loads(seller_row[0])
                    except (json.JSONDecodeError, TypeError):
                        seller_data = get_default_user_data(seller_id, "Unknown")
                else:
                    seller_data = get_default_user_data(seller_id, "Unknown")

                net_price = int(price * 0.9)  # 10% 수수료 제외

                buyer["coin"] -= price
                seller_data["coin"] = seller_data.get("coin", 0) + net_price

                if item_type == "pet":
                    if "pets_owned" not in buyer:
                        buyer["pets_owned"] = []
                    buyer["pets_owned"].append(item_data)
                elif item_type == "title":
                    if "custom_titles" not in buyer:
                        buyer["custom_titles"] = set()
                    if isinstance(buyer["custom_titles"], list):
                        buyer["custom_titles"] = set(buyer["custom_titles"])
                    buyer["custom_titles"].add(item_data["title"])

                c.execute("""
                    INSERT INTO auction_history (seller_id, buyer_id, item_type, item_data, price)
                    VALUES (?, ?, ?, ?, ?)
                """, (seller_id, buyer_id, item_type, item_data_str, price))

                c.execute("DELETE FROM auction_items WHERE id = ?", (auction_id,))

                save_seller_data = {
                    **seller_data,
                    "collection": list(seller_data.get("collection", set())),
                    "custom_titles": list(seller_data.get("custom_titles", set()))
                }

                c.execute("""
                    INSERT OR REPLACE INTO users (user_id, data)
                    VALUES (?, ?)
                """, (seller_id, json.dumps(save_seller_data)))

                c.execute("COMMIT")

                save_user(buyer_id)

                if seller_id in state.users:
                    state.users[seller_id] = seller_data

                return True, {
                    "seller_id": seller_id,
                    "buyer_id": buyer_id,
                    "item_data": item_data,
                    "price": price,
                    "net_price": net_price
                }

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"경매 구매 오류: {e}")
        return False, "구매 처리 중 오류가 발생했습니다."


def get_user_safe(user_id: int, username: str = "Unknown") -> dict:
    """사용자 데이터를 안전하게 조회 (기존 데이터 보존, 올바른 컬럼명)"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()

            c.execute("SELECT data FROM users WHERE user_id = ?", (user_id,))
            row = c.fetchone()

            if row:
                try:
                    user_data = json.loads(row[0])

                    if "collection" in user_data and isinstance(user_data["collection"], list):
                        user_data["collection"] = set(user_data["collection"])
                    if "custom_titles" in user_data and isinstance(user_data["custom_titles"], list):
                        user_data["custom_titles"] = set(user_data["custom_titles"])

                    state.users[user_id] = user_data
                    return user_data
                except (json.JSONDecodeError, TypeError):
                    print(f"사용자 {user_id} 데이터 파싱 오류")

            default_user = get_default_user_data(user_id, username)
            state.users[user_id] = default_user

            save_data = {
                **default_user,
                "collection": list(default_user["collection"]),
                "custom_titles": list(default_user["custom_titles"])
            }

            c.execute("""
                INSERT OR REPLACE INTO users (user_id, data)
                VALUES (?, ?)
            """, (user_id, json.dumps(save_data)))
            conn.commit()

            return default_user

    except Exception as e:
        print(f"사용자 {user_id} 안전 조회 오류: {e}")
        default_user = get_default_user_data(user_id, username)
        state.users[user_id] = default_user
        return default_user


def register_auction_item_safe(user_id: int, item_type: str, item_data: dict, price: int) -> bool:
    """경매 아이템 등록 (안전한 처리, 올바른 컬럼명)"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN EXCLUSIVE")

            try:
                c.execute("SELECT data FROM users WHERE user_id = ?", (user_id,))
                row = c.fetchone()

                if not row:
                    c.execute("ROLLBACK")
                    return False

                user_data = json.loads(row[0])

                if "collection" in user_data and isinstance(user_data["collection"], list):
                    user_data["collection"] = set(user_data["collection"])
                if "custom_titles" in user_data and isinstance(user_data["custom_titles"], list):
                    user_data["custom_titles"] = set(user_data["custom_titles"])

                if item_type == "pet":
                    pets = user_data.get("pets_owned", [])
                    for i, pet in enumerate(pets):
                        if (isinstance(pet, dict) and
                            pet.get("name") == item_data.get("name") and
                            pet.get("rarity") == item_data.get("rarity") and
                            pet.get("level") == item_data.get("level")):
                            pets.pop(i)
                            break
                    else:
                        c.execute("ROLLBACK")
                        return False  # 펫을 찾을 수 없음

                elif item_type == "title":
                    titles = user_data.get("custom_titles", set())
                    if isinstance(titles, list):
                        titles = set(titles)

                    title_name = item_data.get("title", "")
                    if title_name not in titles:
                        c.execute("ROLLBACK")
                        return False  # 칭호를 찾을 수 없음

                    titles.discard(title_name)
                    user_data["custom_titles"] = titles

                expires_at = datetime.datetime.now() + datetime.timedelta(hours=24)
                c.execute("""
                    INSERT INTO auction_items (seller_id, item_type, item_data, price, expires_at)
                    VALUES (?, ?, ?, ?, ?)
                """, (user_id, item_type, json.dumps(item_data), price, expires_at))

                save_data = {
                    **user_data,
                    "collection": list(user_data.get("collection", set())),
                    "custom_titles": list(user_data.get("custom_titles", set()))
                }

                c.execute("""
                    UPDATE users SET data = ? WHERE user_id = ?
                """, (json.dumps(save_data), user_id))

                c.execute("COMMIT")

                state.users[user_id] = user_data

                return True

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"경매 등록 오류: {e}")
        return False


def remove_expired_auctions() -> List[Tuple[int, str, str, int]]:
    """만료된 경매 아이템 제거 및 사용자에게 반환"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("""
                SELECT seller_id, item_type, item_data, price
                FROM auction_items
                WHERE expires_at <= ?
            """, (datetime.datetime.now(),))

            expired_items = c.fetchall()

            for seller_id, item_type, item_data_str, price in expired_items:
                try:
                    item_data = json.loads(item_data_str)
                    user = get_user(seller_id)

                    if item_type == "pet":
                        pets_owned = user.setdefault("pets_owned", [])
                        if isinstance(pets_owned, list):
                            pets_owned.append(item_data)
                        else:
                            user["pets_owned"] = [item_data]
                    else:  # title
                        custom_titles = user.setdefault("custom_titles", set())
                        if isinstance(custom_titles, set):
                            custom_titles.add(item_data.get("title", ""))
                        elif isinstance(custom_titles, list):
                            if item_data.get("title", "") not in custom_titles:
                                custom_titles.append(item_data.get("title", ""))
                        else:
                            user["custom_titles"] = {item_data.get("title", "")}

                    save_user(seller_id)
                    print(f"✅ 만료 아이템 반환 완료: 사용자 {seller_id}, 타입 {item_type}")

                except Exception as e:
                    print(f"❌ 만료 아이템 반환 실패: 사용자 {seller_id} - {e}")
                    continue  # 반환 실패 시 해당 아이템은 삭제하지 않음

            c.execute("DELETE FROM auction_items WHERE expires_at <= ?", (datetime.datetime.now(),))

            c.execute("COMMIT")

            return expired_items

    except Exception as e:
        print(f"❌ 만료된 경매 아이템 제거 오류: {e}")
        return []


def get_user_auction_sales(user_id: int) -> List[Dict[str, Any]]:
    """사용자의 경매 판매 내역"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT item_type, item_data, price, created_at
                FROM auction_history
                WHERE seller_id = ?
                ORDER BY created_at DESC
                LIMIT 10
            """, (user_id,))
            rows = c.fetchall()

        result = []
        for row in rows:
            try:
                result.append({
                    "item_type": row[0],
                    "item_data": json.loads(row[1]),
                    "price": row[2],
                    "created_at": row[3]
                })
            except json.JSONDecodeError as e:
                print(f"판매 내역 데이터 파싱 오류: {e}")
                continue
        return result
    except Exception as e:
        print(f"판매 내역 조회 오류: {e}")
        return []


def get_user_auction_purchases(user_id: int) -> List[Dict[str, Any]]:
    """사용자의 경매 구매 내역"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""
                SELECT item_type, item_data, price, created_at
                FROM auction_history
                WHERE buyer_id = ?
                ORDER BY created_at DESC
                LIMIT 10
            """, (user_id,))
            rows = c.fetchall()

        result = []
        for row in rows:
            try:
                result.append({
                    "item_type": row[0],
                    "item_data": json.loads(row[1]),
                    "price": row[2],
                    "created_at": row[3]
                })
            except json.JSONDecodeError as e:
                print(f"구매 내역 데이터 파싱 오류: {e}")
                continue
        return result
    except Exception as e:
        print(f"구매 내역 조회 오류: {e}")
        return []


def get_user_current_auctions(user_id: int) -> List[Dict[str, Any]]:
    """사용자가 현재 등록 중인 경매 아이템"""
    try:
        return [item for item in get_auction_items() if item.get("seller_id") == user_id]
    except Exception as e:
        print(f"현재 등록 아이템 조회 오류: {e}")
        return []


def get_auction_statistics() -> Dict[str, Any]:
    """경매장 통계 정보"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM auction_items WHERE expires_at > ?", (datetime.datetime.now(),))
            current_items = c.fetchone()[0]

            c.execute("SELECT COUNT(*) FROM auction_history")
            total_trades = c.fetchone()[0]

            c.execute("SELECT SUM(price) FROM auction_history")
            total_volume = c.fetchone()[0] or 0

        return {
            "current_items": current_items,
            "total_trades": total_trades,
            "total_volume": total_volume
        }
    except Exception as e:
        print(f"경매장 통계 조회 오류: {e}")
        return {"current_items": 0, "total_trades": 0, "total_volume": 0}


# =============================================================================
# 초신성 펫 소유권 관리 함수들
# =============================================================================

def update_supernova_owner(pet_name: str, new_owner_id: int) -> bool:
    """초신성 펫 소유권 업데이트"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("""
                UPDATE supernova_owners
                SET owner_id = ?, acquired_at = CURRENT_TIMESTAMP
                WHERE pet_name = ?
            """, (new_owner_id, pet_name))

            c.execute("COMMIT")

            state.supernova_pet_owners[pet_name] = new_owner_id

            return True

    except Exception as e:
        print(f"초신성 펫 소유권 업데이트 오류: {e}")
        return False


def check_supernova_availability(pet_name: str) -> bool:
    """초신성 펫 소유 가능 여부 확인"""
    return state.supernova_pet_owners.get(pet_name) is None


def get_supernova_owners_list() -> Dict[str, Optional[int]]:
    """초신성 펫 소유자 목록 반환"""
    return state.supernova_pet_owners.copy()


# =============================================================================
# PVP 일일 제한 관리 함수들
# =============================================================================

def check_daily_pvp_limit(user_id: int, target_id: int) -> Tuple[bool, str]:
    """일일 PVP 제한 확인"""
    try:
        today = datetime.date.today()

        with get_db_connection() as conn:
            c = conn.cursor()

            c.execute("""
                SELECT battle_count FROM daily_pvp_limits
                WHERE user_id = ? AND target_id = ? AND battle_date = ?
            """, (user_id, target_id, today))

            row = c.fetchone()
            battle_count = row[0] if row else 0

            if battle_count >= 3:
                return False, f"오늘은 더 이상 이 상대와 전투할 수 없습니다. ({battle_count}/3)"
            else:
                return True, f"전투 가능 ({battle_count}/3)"

    except Exception as e:
        print(f"일일 PVP 제한 확인 오류: {e}")
        return True, "확인 실패"


def update_daily_pvp_count(user_id: int, target_id: int) -> bool:
    """일일 PVP 횟수 업데이트"""
    try:
        today = datetime.date.today()

        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute("""
                INSERT INTO daily_pvp_limits (user_id, target_id, battle_date, battle_count)
                VALUES (?, ?, ?, 1)
                ON CONFLICT(user_id, target_id, battle_date)
                DO UPDATE SET battle_count = battle_count + 1
            """, (user_id, target_id, today))

            c.execute("COMMIT")

            return True

    except Exception as e:
        print(f"일일 PVP 횟수 업데이트 오류: {e}")
        return False


def cleanup_old_pvp_limits(days: int = 7) -> int:
    """일정 기간이 지난 일일 PVP 제한 기록 삭제 (기본 7일)"""
    try:
        cutoff = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()

        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")
            c.execute("DELETE FROM daily_pvp_limits WHERE battle_date < ?", (cutoff,))
            deleted_count = c.rowcount
            c.execute("COMMIT")

            return deleted_count

    except Exception as e:
        print(f"오래된 PVP 제한 기록 정리 오류: {e}")
        return 0


# =============================================================================
# 유틸리티 함수들 (트랜잭션 적용)
# =============================================================================

def record_pvp_battle(attacker_id: int, defender_id: int, winner_id: Optional[int], battle_data: dict) -> bool:
    """PVP 전투 기록 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute(
                "INSERT INTO pvp_history (attacker_id, defender_id, winner_id, battle_data) VALUES (?, ?, ?, ?)",
                (attacker_id, defender_id, winner_id, json.dumps(battle_data))
            )

            c.execute("COMMIT")
            return True

    except Exception as e:
        print(f"PVP 기록 저장 오류: {e}")
        return False


def record_transfer(sender_id: int, receiver_id: int, amount: int, net_amount: int) -> bool:
    """송금 기록 저장"""
    try:
        with get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            c.execute(
                "INSERT INTO transfer_history (sender_id, receiver_id, amount, net_amount) VALUES (?, ?, ?, ?)",
                (sender_id, receiver_id, amount, net_amount)
            )

            c.execute("COMMIT")
            return True

    except Exception as e:
        print(f"송금 기록 저장 오류: {e}")
        return False


def equip_custom_title_by_index(user: Dict[str, Any], index: int) -> Optional[str]:
    """인덱스로 커스텀 칭호 장착"""
    try:
        if not isinstance(user, dict) or "custom_titles" not in user:
            return None

        custom_list = sorted(list(user["custom_titles"]))
        if 0 <= index < len(custom_list):
            chosen = custom_list[index]
            user["equipped_title"] = chosen
            return chosen
        return None
    except Exception as e:
        print(f"칭호 장착 오류: {e}")
        return None
