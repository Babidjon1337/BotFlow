125 HTTP method/path combinations; 28 decorated handlers
{'anonymous denial only': 53, 'scenario success': 47, 'scenario negative only': 13, 'shape/opaque 404 only': 12}

| HTTP | Route | Evidence | HTTP statuses |
|---|---|---|---|
| DELETE | `/api/admin/bots/{bot_id}/subscription` | anonymous denial only | 401 |
| DELETE | `/api/admin/logs` | anonymous denial only | 401 |
| DELETE | `/api/bots/{bot_id}` | scenario success | 200,401 |
| DELETE | `/api/bots/{bot_id}/connected-chats/{chat_id}` | anonymous denial only | 401 |
| DELETE | `/api/bots/{bot_id}/leads` | anonymous denial only | 401 |
| DELETE | `/api/bots/{bot_id}/offer` | anonymous denial only | 401 |
| DELETE | `/api/bots/{bot_id}/offer-file` | anonymous denial only | 401 |
| DELETE | `/api/bots/{bot_id}/tariffs/{tariff_id}` | scenario success | 200,401,404 |
| GET | `/` | scenario success | 200 |
| GET | `/api/admin/access-links` | anonymous denial only | 401 |
| GET | `/api/admin/audit-log` | scenario success | 200,401 |
| GET | `/api/admin/bots` | anonymous denial only | 401 |
| GET | `/api/admin/bots/{bot_id}/readiness` | anonymous denial only | 401 |
| GET | `/api/admin/logs/stream` | anonymous denial only | 401 |
| GET | `/api/admin/operations` | anonymous denial only | 401 |
| GET | `/api/admin/overview` | scenario negative only | 401,403 |
| GET | `/api/admin/payments` | scenario success | 200,401,403 |
| GET | `/api/admin/subscriptions` | anonymous denial only | 401 |
| GET | `/api/admin/system` | anonymous denial only | 401 |
| GET | `/api/admin/users` | scenario success | 200,401 |
| GET | `/api/admin/users/{user_id}` | scenario success | 200,401 |
| GET | `/api/billing/catalog` | scenario success | 200,401 |
| GET | `/api/billing/status` | scenario success | 200,401 |
| GET | `/api/bots` | scenario success | 200,401,403 |
| GET | `/api/bots/{bot_id}` | scenario negative only | 401,404 |
| GET | `/api/bots/{bot_id}/audience` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/audience/summary` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/broadcasts` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/connected-chats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/funnel` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/leads` | scenario negative only | 401,404 |
| GET | `/api/bots/{bot_id}/leads/{lead_id}` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/max` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/media-upload-session/{session_id}` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/media/{asset_id}/preview` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/quote` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/readiness` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/stats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/stats/chart` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/subscriptions` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/tariffs` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/tariffs/files/{filename}` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/tariffs/stats` | scenario success | 200,401 |
| GET | `/api/bots/{bot_id}/tariffs/summary` | anonymous denial only | 401 |
| GET | `/api/bots/{bot_id}/tariffs/{tariff_id}` | scenario success | 200,401 |
| GET | `/api/broadcasts/{broadcast_id}` | scenario success | 200,404 |
| GET | `/api/checkout/{payment_id}` | scenario success | 200,404 |
| GET | `/api/checkout/{payment_id}/media` | scenario success | 200,404 |
| GET | `/api/events` | anonymous denial only | 401 |
| GET | `/api/funnel/{bot_id}` | anonymous denial only | 401 |
| GET | `/api/gateway-connections` | anonymous denial only | 401 |
| GET | `/api/legal/offer` | scenario success | 200 |
| GET | `/api/legal/platform` | scenario success | 200 |
| GET | `/api/legal/{slug}` | scenario negative only | 404 |
| GET | `/api/offer` | scenario success | 200 |
| GET | `/legal/offer` | scenario success | 200 |
| GET | `/legal/platform` | scenario success | 200 |
| GET | `/legal/{slug}` | scenario negative only | 404 |
| GET | `/offer` | scenario success | 200 |
| PATCH | `/api/bots/{bot_id}` | scenario success | 200,401,502 |
| POST | `/api/admin/access-links` | anonymous denial only | 401 |
| POST | `/api/admin/access-links/{link_id}/deactivate` | anonymous denial only | 401 |
| POST | `/api/admin/bots/{bot_id}/action` | shape/opaque 404 only | 422 |
| POST | `/api/admin/bots/{bot_id}/archive-leads` | anonymous denial only | 401 |
| POST | `/api/admin/bots/{bot_id}/subscription` | anonymous denial only | 401 |
| POST | `/api/admin/logs/stream` | anonymous denial only | 401 |
| POST | `/api/admin/operations/{payment_id}/retry` | anonymous denial only | 401 |
| POST | `/api/admin/subscriptions/{subscription_id}/cancel` | anonymous denial only | 401 |
| POST | `/api/admin/subscriptions/{subscription_id}/retry` | anonymous denial only | 401 |
| POST | `/api/admin/users/{user_id}/access` | scenario success | 200,403,422 |
| POST | `/api/admin/users/{user_id}/cancel-auto-renew` | anonymous denial only | 401 |
| POST | `/api/admin/users/{user_id}/grant-bot-subscription` | anonymous denial only | 401 |
| POST | `/api/admin/users/{user_id}/lifetime-licenses` | shape/opaque 404 only | 422 |
| POST | `/api/admin/users/{user_id}/pro` | shape/opaque 404 only | 422 |
| POST | `/api/admin/users/{user_id}/vip` | anonymous denial only | 401 |
| POST | `/api/auth` | scenario success | 200,401,403 |
| POST | `/api/billing/activate-bot` | shape/opaque 404 only | 422 |
| POST | `/api/billing/auto-renew` | anonymous denial only | 401 |
| POST | `/api/billing/cancel` | anonymous denial only | 401 |
| POST | `/api/billing/checkout` | scenario negative only | 403,422 |
| POST | `/api/billing/payment-method/confirm` | anonymous denial only | 401 |
| POST | `/api/billing/payment-method/remove` | anonymous denial only | 401 |
| POST | `/api/billing/payment-method/setup` | anonymous denial only | 403 |
| POST | `/api/bots` | scenario success | 200,401 |
| POST | `/api/bots/{bot_id}/broadcasts` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/chat-delivery/verify` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/funnel` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/invoices` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/access/revoke` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/cancel-subscription` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/hide-subscription-purchase` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/refund` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/resume-subscription` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/leads/{lead_id}/payments/{payment_id}/terminate-subscription` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/max` | scenario success | 200,400,404,409,422 |
| POST | `/api/bots/{bot_id}/media` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/media-sync` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/media-upload-session` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/offer-file` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/subscriptions/{subscription_id}/cancel` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/tariffs` | scenario success | 200,422 |
| POST | `/api/bots/{bot_id}/tariffs/upload` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/tariffs/upload-file` | shape/opaque 404 only | 422 |
| POST | `/api/bots/{bot_id}/toggle` | anonymous denial only | 401 |
| POST | `/api/bots/{bot_id}/upload` | shape/opaque 404 only | 422 |
| POST | `/api/broadcasts/{broadcast_id}/cancel` | scenario success | 200,404 |
| POST | `/api/broadcasts/{broadcast_id}/retry` | scenario success | 200,400,404 |
| POST | `/api/checkout/{payment_id}/pay` | scenario success | 200,422 |
| POST | `/api/events` | anonymous denial only | 401 |
| POST | `/api/funnel/{bot_id}` | anonymous denial only | 401 |
| POST | `/api/gateway-connections` | shape/opaque 404 only | 422 |
| POST | `/webhook/billing/yookassa` | scenario negative only | 400 |
| POST | `/webhook/bots/{bot_db_id}` | scenario success | 200,403 |
| POST | `/webhook/main` | scenario success | 200,403 |
| POST | `/webhook/max-payments/{provider}/{max_bot_config_id}` | scenario negative only | 403 |
| POST | `/webhook/max-payments/{provider}/{max_bot_config_id}/` | scenario negative only | 403 |
| POST | `/webhook/max/{bot_id}` | scenario success | 200,400,403 |
| POST | `/webhook/payments/{provider}` | scenario negative only | 400,403 |
| POST | `/webhook/payments/{provider}/` | scenario negative only | 403 |
| POST | `/webhook/payments/{provider}/{tg_bot_id}` | scenario success | 200,403 |
| POST | `/webhook/payments/{provider}/{tg_bot_id}/` | scenario negative only | 403 |
| PUT | `/api/bots/{bot_id}` | scenario negative only | 401,404,409 |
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
