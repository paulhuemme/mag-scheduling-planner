# Accounts and Unit Access

- Existing superusers manage all five units and review requests at `/settings/access/`.
- Registration never sets `is_staff` or `is_superuser`. Selecting a unit creates a pending request; leaving it blank creates a view-only account.
- Approved unit access applies to all scheduling write endpoints for that unit. Other units remain read-only. Access can be revoked by a superuser.
- A superuser sets the shared site password under Settings. Registration stays disabled until it is configured. By default it is also required at login, recovery, and before an existing session can enter the schedules. Rotating it requires existing sessions to enter the new password. The registration-only option disables the extra login/session gate.
- Password and username reset links are emailed, expire after one hour, and become invalid after use. Responses do not reveal whether an account exists. No reset tokens are displayed on the website.

## Email Delivery

Set these environment variables on the server, then restart it:

```text
PLANNER_EMAIL_HOST=smtp.example.org
PLANNER_EMAIL_PORT=587
PLANNER_EMAIL_USER=your-smtp-account
PLANNER_EMAIL_PASSWORD=your-smtp-secret
PLANNER_EMAIL_TLS=true
PLANNER_EMAIL_FROM=MAG-12 Scheduling <noreply@example.org>
```

No SMTP credentials or shared passwords are committed to the source. Recovery forms report that email is unavailable until an SMTP host is configured.

## Deployment

Use HTTPS, a private production `SECRET_KEY`, explicit `ALLOWED_HOSTS`, secure session/CSRF cookies, and a shared Django cache backend for multiple workers. Account endpoints have a cache-backed limit of 20 POST attempts per IP and endpoint over 15 minutes. The default local-memory cache is suitable only for the single-process local server. A shared site password supplements individual credentials; it is not multifactor authentication.
