1. Make sure your files match mine

Everything from this conversation should sit at these exact paths in C:\MPESA APP:

app/Services/Security/EncryptionService.php
app/Services/Security/EncryptionException.php
app/Services/Mpesa/OrganizationCredentialService.php
database/migrations/   (all 11 files, replacing the old folder contents)
database/seeders/2026_11_12_110000_seed_permissions_and_super_admin_role.sql
database/mpesa_app_schema.sql
tests/Unit/EncryptionServiceTest.php
tests/Feature/OrganizationCredentialServiceTest.php
tests/Feature/SchemaIntegrityTest.php

Delete any old migration files with the renamed or shortened names first, or you’ll have duplicates.

1. Check your tools (Git Bash, project root)
export PATH="$PATH:/c/xampp/php"
php -v
php -m | grep -i -E "sodium|pdo_mysql"

php -m must print both sodium and pdo_mysql. If one is missing, enable it in C:\xampp\php\php.ini (remove the ; before its extension= line).

Then in phpMyAdmin’s SQL tab, run SELECT VERSION(); and check the result. You need MariaDB 10.2.1 or newer (or MySQL 8.0.16+). On anything older, CHECK constraints are silently ignored and the amount and phone tests will fail with “ACCEPTED”.

1. Rebuild the database

In phpMyAdmin’s SQL tab:

DROP DATABASE mpesa_app;
CREATE DATABASE mpesa_app CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

Select mpesa_app, open Import, and choose database/mpesa_app_schema.sql. Then check these three counts: 16 tables in the sidebar, SELECT COUNT(*) FROM permissions; returns 23, and SELECT COUNT(*) FROM roles; returns 1.

1. Run the three tests

Type your password silently once, so it stays out of your history:

read -rs DB_PASSWORD; export DB_PASSWORD
export DB_HOST=127.0.0.1 DB_DATABASE=mpesa_app DB_USERNAME=mpesa_app_user

Then run these three commands from C:\MPESA APP:

php tests/Unit/EncryptionServiceTest.php
php tests/Feature/OrganizationCredentialServiceTest.php
php tests/Feature/SchemaIntegrityTest.php
Test A pass looks like
Encryption 14 PASS, then “All tests passed.”
Credentials 10 PASS, then “All tests passed.”
Schema integrity 45 PASS, then “All tests passed.”
5. Check nothing was left behind

Run SELECT COUNT(*) FROM organizations; and the same for users and clients. All should be 0. The tests delete what they create. The permissions and roles tables should still hold their 23 and 1 seeded rows.

If something fails
“Could not open input file”: the file is in the wrong folder or has a different name. Run ls tests/Feature.
“Access denied” or “connection refused”: check that MySQL is running in XAMPP and that your password was typed correctly.
Any FAIL line: copy that line (it says which rule failed) and send it. Remove your password from anything you paste.
Phase 2 is done when
The import gives 16 tables, 23 permissions and 1 role.
All three tests pass with the counts above.
The new files are committed and pushed (check git status shows no .env).
