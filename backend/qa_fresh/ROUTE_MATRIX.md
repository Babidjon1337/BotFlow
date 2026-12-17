125 HTTP method/path combinations; 28 decorated handlers
{'scenario success': 125}

| HTTP | Route | Evidence | HTTP statuses |
|---|---|---|---|
| DELETE | `/api/admin/bots/{bot_id}/subscription` | scenario success | 200,401 |
| DELETE | `/api/admin/logs` | scenario success | 200,401,403 |
| DELETE | `/api/bots/{bot_id}` | scenario success | 200,401 |
| DELETE | `/api/bots/{bot_id}/connected-chats/{chat_id}` | scenario success | 200,401 |
| DELETE | `/api/bots/{bot_id}/leads` | scenario success | 200,401 |
| DELETE | `/api/bots/{bot_id}/offer` | scenario success | 200,401,404 |
| DELETE | `/api/bots/{bot_id}/offer-file` | scenario success | 200,401,404 |
| DELETE | `/api/bots/{bot_id}/tariffs/{tariff_id}` | scenario success | 200,401,404 |
| GET | `/` | scenario success | 200 |
| GET | `/api/admin/access-links` | scenario success | 200,401 |
| GET | `/api/admin/audit-log` | scenario success | 200,401 |
| GET | `/api/admin/bots` | scenario success | 200,401 |
| GET | `/api/admin/bots/{bot_id}/readiness` | scenario success | 200,401 |
| GET | `/api/admin/logs/stream` | scenario success | 200,401 |
| GET | `/api/admin/operations` | scenario success | 200,401 |
| GET | `/api/admin/overview` | scenario success | 200,401,403 |
| GET | `/api/admin/payments` | scenario success | 200,401,403 |
| GET | `/api/admin/subscriptions` | scenario success | 200,401 |
| GET | `/api/admin/system` | scenario success | 200,401 |
| GET | `/api/admin/users` | scenario success | 200,401 |
| GET | `/api/admin/users/{user_id}` | scenario success | 200,401 |
| GET | `/api/billing/catalog` | scenario success | 200,401 |
| GET | `/api/billing/status` | scenario success | 200,401 |
| GET | `/api/bots` | scenario success | 200,401,403 |
| GET | `/api/bots/{bot_id}` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/audience` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/audience/summary` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/broadcasts` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/connected-chats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/funnel` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/leads` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/leads/{lead_id}` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/max` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/media-upload-session/{session_id}` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/media/{asset_id}/preview` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/quote` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/readiness` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/stats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/stats/chart` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/subscriptions` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/tariffs` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/tariffs/files/{filename}` | scenario success | 200,401,404 |
| GET | `/api/bots/{bot_id}/tariffs/stats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/tariffs/summary` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/tariffs/{tariff_id}` | scenario success | 200,401 |
| GET | `/api/broadcasts/{broadcast_id}` | scenario success | 200,404 |
| GET | `/api/checkout/{payment_id}` | scenario success | 200,404 |
| GET | `/api/checkout/{payment_id}/media` | scenario success | 200,404 |
| GET | `/api/events` | scenario success | 200,401 |
| GET | `/api/funnel/{bot_id}` | scenario success | 200,401 |
| GET | `/api/gateway-connections` | scenario success | 200,401 |
| GET | `/api/legal/offer` | scenario success | 200 |
| GET | `/api/legal/platform` | scenario success | 200 |
| GET | `/api/legal/{slug}` | scenario success | 200,404 |
| GET | `/api/offer` | scenario success | 200 |
| GET | `/legal/offer` | scenario success | 200 |
| GET | `/legal/platform` | scenario success | 200 |
| GET | `/legal/{slug}` | scenario success | 200,404 |
| GET | `/offer` | scenario success | 200 |
| PATCH | `/api/bots/{bot_id}` | scenario success | 200,401,502 |
| POST | `/api/admin/access-links` | scenario success | 200,401 |
| POST | `/api/admin/access-links/{link_id}/deactivate` | scenario success | 200,401,403 |
| POST | `/api/admin/bots/{bot_id}/action` | scenario success | 200,403,422 |
| POST | `/api/admin/bots/{bot_id}/archive-leads` | scenario success | 200,401,403 |
| POST | `/api/admin/bots/{bot_id}/subscription` | scenario success | 200,401 |
| POST | `/api/admin/logs/stream` | scenario success | 200,401 |
| POST | `/api/admin/operations/{payment_id}/retry` | scenario success | 200,401,403,422 |
| POST | `/api/admin/subscriptions/{subscription_id}/cancel` | scenario success | 200,401 |
| POST | `/api/admin/subscriptions/{subscription_id}/retry` | scenario success | 200,401,403,422 |
| POST | `/api/admin/users/{user_id}/access` | scenario success | 200,403,422 |
| POST | `/api/admin/users/{user_id}/cancel-auto-renew` | scenario success | 200,401 |
| POST | `/api/admin/users/{user_id}/grant-bot-subscription` | scenario success | 200,401,422 |
| POST | `/api/admin/users/{user_id}/lifetime-licenses` | scenario success | 200,403,422 |
| POST | `/api/admin/users/{user_id}/pro` | scenario success | 200,422 |
| POST | `/api/admin/users/{user_id}/vip` | scenario success | 200,401 |
| POST | `/api/auth` | scenario success | 200,401,403 |
| POST | `/api/billing/activate-bot` | scenario success | 200,409,422 |
| POST | `/api/billing/auto-renew` | scenario success | 200,401 |
| POST | `/api/billing/cancel` | scenario success | 200,401 |
| POST | `/api/billing/checkout` | scenario success | 200,403,422 |
| POST | `/api/billing/payment-method/confirm` | scenario success | 200,401,404,409 |
| POST | `/api/billing/payment-method/remove` | scenario success | 200,401 |
| POST | `/api/billing/payment-method/setup` | scenario success | 200,403,422 |
| POST | `/api/bots` | scenario success | 200,401 |
| POST | `/api/bots/{bot_id}/broadcasts` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/chat-delivery/verify` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/funnel` | scenario success | 200,401,422 |
| POST | `/api/bots/{bot_id}/invoices` | scenario success | 200,400,422 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/access/revoke` | scenario success | 200,401,404 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/cancel-subscription` | scenario success | 200,401,404 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/hide-subscription-purchase` | scenario success | 200,401,409 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/refund` | scenario success | 200,400,401,404,409 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/resume-subscription` | scenario success | 200,401,409 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/terminate-subscription` | scenario success | 200,401 |
| POST | `/api/bots/{bot_id}/max` | scenario success | 200,400,404,409,422 |
| POST | `/api/bots/{bot_id}/media` | scenario success | 200,415,422 |
| POST | `/api/bots/{bot_id}/media-sync` | scenario success | 200,401,409 |
| POST | `/api/bots/{bot_id}/media-upload-session` | scenario success | 200,401,409 |
| POST | `/api/bots/{bot_id}/offer-file` | scenario success | 200,409,422 |
| POST | `/api/bots/{bot_id}/subscriptions/{subscription_id}/cancel` | scenario success | 200,401,404 |
| POST | `/api/bots/{bot_id}/tariffs` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/tariffs/upload` | scenario success | 200,400,422 |
| POST | `/api/bots/{bot_id}/tariffs/upload-file` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/toggle` | scenario success | 200,401,403 |
| POST | `/api/bots/{bot_id}/upload` | scenario success | 200,422 |
| POST | `/api/broadcasts/{broadcast_id}/cancel` | scenario success | 200,404 |
| POST | `/api/broadcasts/{broadcast_id}/retry` | scenario success | 200,400,404 |
| POST | `/api/checkout/{payment_id}/pay` | scenario success | 200,422 |
| POST | `/api/events` | scenario success | 200,401 |
| POST | `/api/funnel/{bot_id}` | scenario success | 200,401 |
| POST | `/api/gateway-connections` | scenario success | 200,400,422 |
| POST | `/webhook/billing/yookassa` | scenario success | 200,400,403 |
| POST | `/webhook/bots/{bot_db_id}` | scenario success | 200,403 |
| POST | `/webhook/main` | scenario success | 200,403 |
| POST | `/webhook/max-payments/{provider}/{max_bot_config_id}` | scenario success | 200,403 |
| POST | `/webhook/max-payments/{provider}/{max_bot_config_id}/` | scenario success | 200,403 |
| POST | `/webhook/max/{bot_id}` | scenario success | 200,400,403 |
| POST | `/webhook/payments/{provider}` | scenario success | 200,400,403 |
| POST | `/webhook/payments/{provider}/` | scenario success | 200,403 |
| POST | `/webhook/payments/{provider}/{tg_bot_id}` | scenario success | 200,403 |
| POST | `/webhook/payments/{provider}/{tg_bot_id}/` | scenario success | 200,403 |
| PUT | `/api/bots/{bot_id}` | scenario success | 200,401,404,409 |
| PUT | `/api/bots/{bot_id}/funnel` | scenario success | 200,401 |
| PUT | `/api/bots/{bot_id}/tariffs/{tariff_id}` | scenario success | 200,401 |
| PUT | `/api/profile/notification-settings` | scenario success | 200,401,422 |

## Handler inventory
- handlers/main_bot.py:18 start_command_handler
- handlers/main_bot.py:96 main_video_learning_handler
- handlers/main_bot.py:110 main_create_bot_handler
- handlers/user_bot.py:49 on_user_bot_error
- handlers/user_bot.py:56 on_my_chat_member_update
- handlers/user_bot.py:106 refresh_paid_chat_access
- handlers/user_bot.py:137 approve_paid_chat_access
- handlers/user_bot.py:169 apply_paid_chat_access
- handlers/user_bot.py:258 start_command_handler
- handlers/user_bot.py:436 on_cancel_upload_callback
- handlers/user_bot.py:530 on_owner_media_message
- handlers/user_bot.py:672 process_agreement
- handlers/user_bot.py:711 process_application_button
- handlers/user_bot.py:1160 process_payment_button
- handlers/user_bot.py:1217 process_tariff_choice
- handlers/user_bot.py:1254 return_to_tariff_choices
- handlers/user_bot.py:1268 process_dummy_pay
- handlers/user_bot.py:1276 process_free_tariff_claim
- handlers/user_bot.py:1468 process_broadcast_tariffs
- handlers/user_bot.py:1492 process_broadcast_tariff_choice
- handlers/user_bot.py:1516 process_manual_invoice_choice
- handlers/user_bot.py:1608 return_to_manual_invoice_choices
- handlers/user_bot.py:1879 cmd_subscriptions
- handlers/user_bot.py:1896 cb_subscriptions
- handlers/user_bot.py:1913 cb_subscription_page
- handlers/user_bot.py:1939 cb_noop
- handlers/user_bot.py:1948 cb_cancel_subscription
- handlers/user_bot.py:2000 cb_resume_subscription
