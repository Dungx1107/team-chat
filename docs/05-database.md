# 5. Domain và database

Nguồn persistence là [models.py](../backend/app/infra/db/models.py); domain nằm trong [domain/models](../backend/app/domain/models/). Môi trường ứng dụng dùng Supabase PostgreSQL qua SQLAlchemy; benchmark mặc định dùng PostgreSQL 16 local. Không có DB local trong Compose ứng dụng.

## Domain, ORM và schema

| Dạng | Vai trò |
|---|---|
| Domain entity | Luật nghiệp vụ và hành vi: User, RefreshToken, Room, RoomMember, Message, Attachment, Reaction, Call, CallParticipant |
| ORM model | Cột, relationship, index/constraint và mapping DB |
| Pydantic schema | Contract request/response HTTP |

RoomRepository quản lý cả membership/ban, CallRepository quản lý cả participant. InviteRepository hiện trả RoomInviteModel, chưa có entity/domain port riêng cho lời mời. Một Message entity có thể chứa sender/attachment/reaction được ghép để render.

## Quan hệ chính

```mermaid
erDiagram
    USERS ||--o{ REFRESH_TOKENS : owns
    USERS ||--o{ ROOMS : owns
    USERS ||--o{ ROOM_MEMBERS : joins
    ROOMS ||--o{ ROOM_MEMBERS : contains
    ROOMS ||--o{ ROOM_INVITES : has
    USERS ||--o{ ROOM_INVITES : receives
    ROOMS ||--o{ ROOM_BANS : has
    USERS ||--o{ ROOM_BANS : affected
    ROOMS ||--o{ MESSAGES : contains
    USERS ||--o{ MESSAGES : sends
    USERS ||--o{ ATTACHMENTS : uploads
    ATTACHMENTS o|--o{ MESSAGES : referenced
    MESSAGES ||--o{ REACTIONS : receives
    USERS ||--o{ REACTIONS : creates
    ROOMS o|--o{ CALLS : hosts
    USERS ||--o{ CALLS : initiates
    CALLS ||--o{ CALL_PARTICIPANTS : contains
    USERS ||--o{ CALL_PARTICIPANTS : participates
```

Sơ đồ tóm tắt, không liệt kê mọi FK phụ như inviter, pinner, banned_by và self-reference của message. FK attachment không có unique constraint buộc quan hệ một-một ở DB.

## Bảng ORM

Các bảng dưới đây được rút từ khai báo Column trong mã, không phải introspection schema Supabase đang chạy. Default ghi trong bảng là `Column(default=...)` phía SQLAlchemy, không mặc định đồng nghĩa PostgreSQL server default. Chỉ ghi NOT NULL khi có khai báo tương ứng; PK có ràng buộc riêng của DB.

### `users`

Model: `UserModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK; index |
| `email` | `String(255)` | UNIQUE; NOT NULL; index |
| `username` | `String(50)` | UNIQUE; NOT NULL; index |
| `password_hash` | `String(255)` | — |
| `first_name` | `String(50)` | NOT NULL |
| `last_name` | `String(50)` | NOT NULL |
| `is_active` | `Boolean` | default True; NOT NULL |
| `avatar_url` | `String(255)` | — |
| `bio` | `String(500)` | — |
| `status` | `String(100)` | — |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

### `refresh_tokens`

Model: `RefreshTokenModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `token_hash` | `String(255)` | UNIQUE; NOT NULL; index |
| `expires_at` | `DateTime` | NOT NULL |
| `is_revoked` | `Boolean` | default False; NOT NULL |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

### `rooms`

Model: `RoomModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK; index |
| `name` | `String(150)` | NOT NULL |
| `description` | `String(300)` | — |
| `is_private` | `Boolean` | default False; NOT NULL; index |
| `owner_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL |
| `avatar_url` | `String(500)` | — |
| `theme_color` | `String(20)` | — |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

### `room_members`

Model: `RoomMemberModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `room_id` | `Integer` | FK → rooms.id; ON DELETE CASCADE; NOT NULL; index |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `role` | `String(20)` | default 'MEMBER'; NOT NULL |
| `nickname` | `String(100)` | — |
| `joined_at` | `DateTime` | default datetime.utcnow; NOT NULL |

Ràng buộc/index bổ sung:

- `UniqueConstraint('room_id', 'user_id', name='uq_room_member')`

### `room_invites`

Model: `RoomInviteModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `room_id` | `Integer` | FK → rooms.id; ON DELETE CASCADE; NOT NULL; index |
| `inviter_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `invitee_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `status` | `String(20)` | default 'PENDING'; NOT NULL; index |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |
| `responded_at` | `DateTime` | — |

Ràng buộc/index bổ sung:

- `UniqueConstraint('room_id', 'invitee_id', 'status', name='uq_room_invite_status')`

### `room_bans`

Model: `RoomBanModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `room_id` | `Integer` | FK → rooms.id; ON DELETE CASCADE; NOT NULL; index |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `banned_by` | `Integer` | FK → users.id; ON DELETE SET NULL |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

Ràng buộc/index bổ sung:

- `UniqueConstraint('room_id', 'user_id', name='uq_room_ban')`

### `attachments`

Model: `AttachmentModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `filename` | `String(255)` | NOT NULL |
| `stored_name` | `String(255)` | UNIQUE; NOT NULL; index |
| `content_type` | `String(120)` | NOT NULL |
| `size_bytes` | `BigInteger` | NOT NULL |
| `uploaded_by` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

### `messages`

Model: `MessageModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK; index |
| `room_id` | `Integer` | FK → rooms.id; ON DELETE CASCADE; NOT NULL; index |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `content` | `Text` | NOT NULL; default '' |
| `message_type` | `String(20)` | default 'TEXT'; NOT NULL |
| `attachment_id` | `Integer` | FK → attachments.id; ON DELETE SET NULL |
| `is_deleted` | `Boolean` | default False; NOT NULL |
| `edited_at` | `DateTime` | — |
| `reply_to_id` | `Integer` | FK → messages.id; ON DELETE SET NULL |
| `forwarded_from_id` | `Integer` | FK → messages.id; ON DELETE SET NULL |
| `pinned` | `Boolean` | default False; NOT NULL |
| `pinned_at` | `DateTime` | — |
| `pinned_by` | `Integer` | FK → users.id; ON DELETE SET NULL |
| `deleted_at` | `DateTime` | — |
| `client_job_id` | `String(64)` | UNIQUE |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL; index |

Ràng buộc/index bổ sung:

- `Index('ix_messages_room_created', 'room_id', 'created_at')`
- `Index('ix_messages_room_pinned', 'room_id', 'pinned')`

### `reactions`

Model: `ReactionModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `message_id` | `Integer` | FK → messages.id; ON DELETE CASCADE; NOT NULL; index |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `emoji` | `String(16)` | NOT NULL |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL |

Ràng buộc/index bổ sung:

- `UniqueConstraint('message_id', 'user_id', 'emoji', name='uq_reaction_once')`

### `calls`

Model: `CallModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `room_id` | `Integer` | FK → rooms.id; ON DELETE SET NULL; index |
| `initiator_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `kind` | `String(10)` | NOT NULL; default 'VIDEO' |
| `mode` | `String(10)` | NOT NULL; default 'DIRECT'; index |
| `status` | `String(20)` | NOT NULL; default 'RINGING'; index |
| `created_at` | `DateTime` | default datetime.utcnow; NOT NULL; index |
| `answered_at` | `DateTime` | — |
| `ended_at` | `DateTime` | — |
| `media_cleanup_pending` | `Boolean` | NOT NULL; default False |

### `call_participants`

Model: `CallParticipantModel`.

| Cột | Kiểu khai báo | Ràng buộc/default khai báo |
|---|---|---|
| `id` | `Integer` | PK |
| `call_id` | `Integer` | FK → calls.id; ON DELETE CASCADE; NOT NULL; index |
| `user_id` | `Integer` | FK → users.id; ON DELETE CASCADE; NOT NULL; index |
| `state` | `String(20)` | NOT NULL; default 'INVITED' |
| `joined_at` | `DateTime` | — |
| `left_at` | `DateTime` | — |
| `connection_deadline` | `DateTime` | — |
| `session_id` | `String(100)` | — |

Ràng buộc/index bổ sung:

- `UniqueConstraint('call_id', 'user_id', name='uq_call_participant')`

## Các trường phục vụ cơ chế kiến trúc

| Trường | Mục đích |
|---|---|
| `messages.client_job_id` | Idempotency khi job queue được xử lý lại, có unique constraint/index |
| `calls.media_cleanup_pending` | Giữ việc cleanup LiveKit cần thử lại |
| `call_participants.connection_deadline` | Deadline admission/reconnect |
| `call_participants.session_id` | SID media session xác nhận từ LiveKit |

GROUP có participant CONNECTING/RECONNECTING ngoài INVITED/JOINED/DECLINED/LEFT. `active_participant_ids` của domain trả JOINED, không phải mọi participant được giữ chỗ đều đang có media. GROUP answered_at được xác lập theo quá trình xác nhận media; không mặc định luôn bằng created_at.

## Unit of Work và query

[SqlAlchemyUnitOfWork](../backend/app/infra/db/unit_of_work.py) sở hữu session riêng. Các repository trong UoW dùng flush; service commit transaction cho room + OWNER, token rotation hoặc attachment + FILE message. Upload Storage không giữ transaction DB ghi xuyên suốt và không thuộc atomic commit DB.

[MessageRepository](../backend/app/repositories/message_repo.py) eager-load sender/attachment/reactions trong các đường đọc, tránh lazy-load từng tin ở các nhánh đó. Lịch sử sắp xếp mới nhất trước, limit/offset rồi đảo lại để trả cũ → mới. Không suy rằng mọi endpoint hoặc mọi bảng đều đã hết N+1. [RoomRepository](../backend/app/repositories/room_repo.py) có batch summary cho đường danh sách phòng; [queries](../backend/app/queries/room_queries.py) bổ sung Cache-Aside.

## Startup migration và bảng ledger

[main.py](../backend/app/main.py) tạo bảng thiếu qua `create_all()`, sau đó gọi [startup_migrations.py](../backend/app/infra/db/startup_migrations.py) với danh sách SQL. Helper PostgreSQL tạo thêm `startup_migrations` bằng SQL, ngoài 11 bảng ORM:

| Cột ledger | Vai trò |
|---|---|
| `id` | Mã băm nội dung lệnh, PK |
| `statement` | SQL đã áp dụng |
| `applied_at` | Mốc áp dụng do DB cấp |

Helper dùng advisory lock để tuần tự hóa giữa worker; chỉ chạy lệnh chưa có ledger, mỗi lệnh một transaction, có lock timeout/retry. Danh sách hiện bù schema OAuth/profile, nickname, SFU participant/cleanup và idempotency queue. Không có Alembic và không tự sinh SQL cho mọi thay đổi ORM.

## Xóa và vòng đời object

FK on-delete áp dụng cho dữ liệu DB theo schema thật. Soft-delete message không xóa dòng; xóa phòng có thể cascade tin/membership và đặt room_id của call thành NULL. Các cascade DB không tự gọi Supabase Storage để xóa object. Không coi xóa tin/phòng là đã dọn toàn bộ file.

Ràng buộc `uq_room_invite_status` bao gồm `(room_id, invitee_id, status)`. Theo cấu trúc này, lịch sử có nhiều invite cùng trạng thái cho cùng phòng/người nhận có nguy cơ xung đột, và luồng accept hiện không dùng một UoW chung cho mọi ghi. Đây là giới hạn suy từ mã/schema, không phải báo cáo tái hiện runtime mới. Tài liệu không thực hiện sửa constraint.

Cách vận hành/migration xem [RUN_GUIDE](../RUN_GUIDE.md#114-schema-database); quyền dữ liệu xem [06](06-authentication-authorization.md).
