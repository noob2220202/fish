# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 모듈 간에 공유되는 가변(mutable) 전역 상태.

다른 모든 모듈은 이 모듈 자체를 임포트해서 속성으로 접근해야 한다.
    import fishing_state as state
    state.users[user_id] = ...

`from fishing_state import users` 처럼 이름만 꺼내 쓰면, 이 모듈 안에서
`users = {...}` 식으로 재할당될 때 다른 모듈은 옛 객체를 계속 참조하게 되는
버그가 생긴다 (예전 단일 파일 버전에서 실제로 ad_list 가 이런 식으로
재할당되고 있었음). 항상 모듈 속성으로 접근할 것.
"""

maintenance_mode = False
users: dict = {}

legendary_functions = None

# 공지/송금/전투 대기 상태
pending_announcement: dict = {}
pending_amounts: dict = {}
pending_transfers: dict = {}
pending_pvps: dict = {}
pending_pvp_jobs: dict = {}

# 광고 시스템
ad_list: dict = {}  # {name: {content, total_views, daily_views, registered_date, ...}}
ad_cooldowns: dict = {}  # {user_id: last_ad_time}
pending_ad_confirmations: dict = {}  # {user_id: {ad_name, reward_info}}

# 암호화폐 시스템
current_prices: dict = {}
price_changes: dict = {}  # 24시간 변동률
admin_price_manipulation: dict = {}
pending_crypto_trades: dict = {}
pending_futures_trades: dict = {}
pending_coingive: dict = {}
pending_coinremove: dict = {}

# 관리자 대기 상태
pending_pet_remove: dict = {}
pending_equipment_remove: dict = {}
pending_inventory_clear: dict = {}
pending_data_reset: dict = {}

# 경고/벤 시스템
user_warnings: dict = {}  # {user_id: warning_count}
banned_users: set = set()

# 매크로 감지
user_fishing_intervals: dict = {}  # {user_id: [timestamps]}
macro_suspects: dict = {}  # {user_id: consecutive_count}

# 초신성 펫 소유자 추적
supernova_pet_owners: dict = {}

# 경매장 시스템
auction_items: dict = {}
auction_counter: int = 1
pending_auction_registration: dict = {}
pending_auction_pet_selection: dict = {}
pending_auction_title_selection: dict = {}
pending_auction_price_input: dict = {}
