<?php

declare(strict_types=1);

/**
 * Database integrity tests: proves the SCHEMA itself rejects cross-organization
 * links, invalid amounts, duplicates and mismatched role assignments, so these
 * rules do not depend on PHP code being bug-free.
 *
 * Run it against a DEVELOPMENT database only. It creates throw-away rows
 * (two organizations, clients, users, payments...) and removes them at the end.
 *
 * Needs the same variables as your .env: DB_HOST, DB_PORT, DB_DATABASE,
 * DB_USERNAME, DB_PASSWORD.
 *
 * Run from the project root:   php tests/Feature/SchemaIntegrityTest.php
 */

$failures = 0;

function test(string $name, callable $fn): void
{
    global $failures;
    try {
        $fn();
        echo "PASS  {$name}\n";
    } catch (Throwable $e) {
        $failures++;
        echo "FAIL  {$name}  ->  " . $e->getMessage() . "\n";
    }
}

/** The statement must succeed. */
function expectOk(string $name, callable $fn): void
{
    test($name, $fn);
}

/** The database must reject the statement, and the error must name one of $needles. */
function expectRejected(string $name, array $needles, callable $fn): void
{
    test($name, function () use ($needles, $fn) {
        try {
            $fn();
        } catch (PDOException $e) {
            foreach ($needles as $needle) {
                if (str_contains($e->getMessage(), $needle)) {
                    return;
                }
            }
            throw new RuntimeException('Rejected, but not by the expected rule: ' . substr($e->getMessage(), 0, 220));
        }
        throw new RuntimeException('The database ACCEPTED this, but it should have been rejected');
    });
}

function insert(PDO $pdo, string $table, array $row): int
{
    $cols = array_keys($row);
    $sql = 'INSERT INTO ' . $table . ' (' . implode(', ', $cols) . ') VALUES ('
        . implode(', ', array_map(fn($c) => ':' . $c, $cols)) . ')';
    $pdo->prepare($sql)->execute($row);

    return (int) $pdo->lastInsertId();
}

function stk(PDO $pdo, int $org, int $client, array $override = []): int
{
    return insert($pdo, 'stk_requests', array_merge([
        'organization_id'    => $org,
        'client_id'          => $client,
        'environment'        => 'sandbox',
        'merchant_reference' => 'ORD-' . bin2hex(random_bytes(3)),
        'request_hash'       => hash('sha256', random_bytes(8)),
        'phone'              => '254712345678',
        'amount'             => '100.00',
        'callback_token'     => bin2hex(random_bytes(32)),
    ], $override));
}

function txn(PDO $pdo, int $org, int $client, int $stkId, array $override = []): int
{
    return insert($pdo, 'transactions', array_merge([
        'organization_id'    => $org,
        'client_id'          => $client,
        'stk_request_id'     => $stkId,
        'merchant_reference' => 'ORD-x',
        'phone'              => '254712345678',
        'amount'             => '100.00',
    ], $override));
}

function callback(PDO $pdo, ?int $org, ?int $stkId): int
{
    return insert($pdo, 'callbacks', [
        'organization_id' => $org,
        'stk_request_id'  => $stkId,
        'raw_payload'     => '{}',
        'payload_hash'    => str_repeat('a', 64),
    ]);
}

function delivery(PDO $pdo, int $org, int $client, int $webhook, int $txn, string $event = 'payment.succeeded'): int
{
    return insert($pdo, 'webhook_deliveries', [
        'organization_id' => $org,
        'client_id'       => $client,
        'webhook_id'      => $webhook,
        'transaction_id'  => $txn,
        'event'           => $event,
        'payload'         => '{}',
    ]);
}

function userRole(PDO $pdo, int $user, int $role, int $scope): void
{
    $pdo->prepare('INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (?, ?, ?)')
        ->execute([$user, $role, $scope]);
}

$pdo = new PDO(
    sprintf(
        'mysql:host=%s;port=%s;dbname=%s;charset=utf8mb4',
        getenv('DB_HOST') ?: '127.0.0.1',
        getenv('DB_PORT') ?: '3306',
        getenv('DB_DATABASE') ?: ''
    ),
    getenv('DB_USERNAME') ?: 'root',
    getenv('DB_PASSWORD') ?: '',
    [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]
);

echo 'Database: ' . $pdo->query('SELECT VERSION()')->fetchColumn() . "\n\n";

$tag = bin2hex(random_bytes(4));
$created = ['orgs' => [], 'users' => [], 'roles' => []];

try {
    // ---------------------------------------------------------------- fixtures
    $orgA = insert($pdo, 'organizations', ['name' => "__t_orgA_{$tag}", 'contact_email' => "a-{$tag}@example.invalid"]);
    $orgB = insert($pdo, 'organizations', ['name' => "__t_orgB_{$tag}", 'contact_email' => "b-{$tag}@example.invalid"]);
    $created['orgs'] = [$orgA, $orgB];

    $mkClient = fn(int $org, string $n) => insert($pdo, 'clients', [
        'organization_id' => $org,
        'name' => $n . $tag,
        'api_key_id' => "k-{$n}-{$tag}",
        'api_secret_hash' => 'x',
    ]);
    $clientA1 = $mkClient($orgA, 'A1');
    $clientA2 = $mkClient($orgA, 'A2');
    $clientB1 = $mkClient($orgB, 'B1');

    $userA = insert($pdo, 'users', ['organization_id' => $orgA, 'name' => 'ua', 'email' => "ua-{$tag}@example.invalid", 'password_hash' => 'x']);
    $userB = insert($pdo, 'users', ['organization_id' => $orgB, 'name' => 'ub', 'email' => "ub-{$tag}@example.invalid", 'password_hash' => 'x']);
    $userP = insert($pdo, 'users', ['name' => 'up', 'email' => "up-{$tag}@example.invalid", 'password_hash' => 'x']); // platform user
    $created['users'] = [$userA, $userB, $userP];

    $roleA = insert($pdo, 'roles', ['organization_id' => $orgA, 'name' => "RoleA {$tag}"]);
    $roleB = insert($pdo, 'roles', ['organization_id' => $orgB, 'name' => "RoleB {$tag}"]);
    $roleP = insert($pdo, 'roles', ['name' => "RoleP {$tag}"]); // platform role (organization_id NULL)
    $created['roles'] = [$roleA, $roleB, $roleP];

    $hookRow = fn(int $org, int $client) => insert($pdo, 'merchant_webhooks', [
        'organization_id' => $org,
        'client_id' => $client,
        'url' => 'https://example.invalid/hook',
        'signing_secret_enc' => 'v1:AAAA',
        'key_version' => 1,
    ]);

    // ------------------------------------------------- 1. a valid chain works
    $stkA1 = $txnA1 = $hookA1 = $stkA2 = $txnA2 = $hookA2 = 0;
    expectOk('valid chain: stk request -> transaction -> webhook -> delivery', function () use ($pdo, $orgA, $clientA1, $clientA2, &$stkA1, &$txnA1, &$hookA1, &$stkA2, &$txnA2, &$hookA2, $hookRow) {
        $stkA1 = stk($pdo, $orgA, $clientA1);
        $txnA1 = txn($pdo, $orgA, $clientA1, $stkA1);
        $hookA1 = $hookRow($orgA, $clientA1);
        delivery($pdo, $orgA, $clientA1, $hookA1, $txnA1);

        $stkA2 = stk($pdo, $orgA, $clientA2);
        $txnA2 = txn($pdo, $orgA, $clientA2, $stkA2);
        $hookA2 = $hookRow($orgA, $clientA2);
    });

    // ------------------------------------- 2. cross-organization payment links
    expectRejected(
        'stk request cannot use a client from another organization',
        ['fk_stk_org_client'],
        fn() => stk($pdo, $orgA, $clientB1)
    );

    expectRejected(
        'transaction cannot use a client from another organization',
        ['fk_txn_org_client'],
        function () use ($pdo, $orgA, $clientA1, $clientB1) {
            txn($pdo, $orgA, $clientB1, stk($pdo, $orgA, $clientA1));
        }
    );

    expectRejected(
        'transaction cannot differ from the client that made the stk request (same organization)',
        ['fk_txn_client_stk'],
        function () use ($pdo, $orgA, $clientA1, $clientA2) {
            txn($pdo, $orgA, $clientA2, stk($pdo, $orgA, $clientA1));
        }
    );

    expectRejected(
        'transaction cannot attach to another organization\'s stk request',
        ['fk_txn_org_stk', 'fk_txn_client_stk'],
        function () use ($pdo, $orgA, $orgB, $clientA1, $clientB1) {
            txn($pdo, $orgA, $clientA1, stk($pdo, $orgB, $clientB1));
        }
    );

    // ------------------------------------------------------------- 3. callbacks
    expectOk(
        'unmatched callback (no organization, no stk request) is allowed',
        fn() => callback($pdo, null, null)
    );
    expectOk(
        'matched callback with the correct organization is allowed',
        function () use ($pdo, $orgA, &$stkA1) {
            callback($pdo, $orgA, $stkA1);
        }
    );
    expectRejected(
        'callback cannot be matched to another organization\'s stk request',
        ['fk_callbacks_org_stk'],
        function () use ($pdo, $orgB, &$stkA1) {
            callback($pdo, $orgB, $stkA1);
        }
    );
    expectRejected(
        'callback with only an organization (no stk request) is rejected',
        ['chk_callbacks_matched_together'],
        fn() => callback($pdo, $orgA, null)
    );
    expectRejected(
        'callback with only a stk request (no organization) is rejected',
        ['chk_callbacks_matched_together'],
        function () use ($pdo, &$stkA1) {
            callback($pdo, null, $stkA1);
        }
    );

    // -------------------------------------------------------------- 4. webhooks
    expectRejected(
        'webhook cannot be created for another organization\'s client',
        ['fk_webhooks_org_client'],
        fn() => $hookRow($orgA, $clientB1)
    );

    expectRejected(
        'delivery cannot pair a webhook with a different client\'s transaction',
        ['fk_deliveries_client_txn'],
        function () use ($pdo, $orgA, $clientA1, &$hookA1, &$txnA2) {
            delivery($pdo, $orgA, $clientA1, $hookA1, $txnA2);
        }
    );
    expectRejected(
        'delivery cannot use a different client\'s webhook',
        ['fk_deliveries_client_webhook'],
        function () use ($pdo, $orgA, $clientA1, &$hookA2, &$txnA1) {
            delivery($pdo, $orgA, $clientA1, $hookA2, $txnA1, 'payment.failed');
        }
    );
    expectRejected(
        'delivery cannot claim another organization for a client',
        ['fk_deliveries_org_client'],
        function () use ($pdo, $orgB, $clientA1, &$hookA1, &$txnA1) {
            delivery($pdo, $orgB, $clientA1, $hookA1, $txnA1, 'payment.cancelled');
        }
    );
    expectRejected(
        'the same notification cannot be recorded twice',
        ['uq_deliveries_unique_event'],
        function () use ($pdo, $orgA, $clientA1, &$hookA1, &$txnA1) {
            delivery($pdo, $orgA, $clientA1, $hookA1, $txnA1);
        }
    );

    // ------------------------------------------------------ 5. user and role scope
    expectOk('organization user + role of the same organization', fn() => userRole($pdo, $userA, $roleA, $orgA));
    expectOk('other organization user + its own role', fn() => userRole($pdo, $userB, $roleB, $orgB));
    expectOk('platform user + platform role', fn() => userRole($pdo, $userP, $roleP, 0));

    expectRejected(
        'organization user cannot get another organization\'s role (scope of the role)',
        ['fk_user_roles_role'],
        fn() => userRole($pdo, $userA, $roleB, $orgA)
    );
    expectRejected(
        'organization user cannot get another organization\'s role (scope of the user)',
        ['fk_user_roles_user'],
        fn() => userRole($pdo, $userA, $roleB, $orgB)
    );
    expectRejected(
        'organization user cannot get a platform role',
        ['fk_user_roles_role'],
        fn() => userRole($pdo, $userB, $roleP, $orgB)
    );
    expectRejected(
        'organization user cannot get a platform role (claiming platform scope)',
        ['fk_user_roles_user'],
        fn() => userRole($pdo, $userB, $roleP, 0)
    );
    expectRejected(
        'platform user cannot get an organization role',
        ['fk_user_roles_role'],
        fn() => userRole($pdo, $userP, $roleA, 0)
    );
    expectRejected(
        'two platform roles cannot share a name',
        ['uq_roles_scope_name'],
        fn() => insert($pdo, 'roles', ['name' => "RoleP {$tag}"])
    );

    // ------------------------------------------------- 6. amounts and phone format
    expectRejected(
        'stk request amount of 0 is rejected',
        ['chk_stk_amount_positive'],
        fn() => stk($pdo, $orgA, $clientA1, ['amount' => '0.00'])
    );
    expectRejected(
        'stk request negative amount is rejected',
        ['chk_stk_amount_positive'],
        fn() => stk($pdo, $orgA, $clientA1, ['amount' => '-5.00'])
    );
    expectRejected(
        'transaction amount of 0 is rejected',
        ['chk_txn_amount_positive'],
        function () use ($pdo, $orgA, $clientA1) {
            txn($pdo, $orgA, $clientA1, stk($pdo, $orgA, $clientA1), ['amount' => '0.00']);
        }
    );
    expectRejected(
        'phone number not in 254 format is rejected',
        ['chk_stk_phone_format'],
        fn() => stk($pdo, $orgA, $clientA1, ['phone' => '0712345678'])
    );
    expectOk('phone numbers starting 2547 and 2541 are accepted', function () use ($pdo, $orgA, $clientA1) {
        stk($pdo, $orgA, $clientA1, ['phone' => '254712345678']);
        stk($pdo, $orgA, $clientA1, ['phone' => '254112345678']);
    });

    // ------------------------------------------------------- 7. duplicate protection
    $idemKey = 'idem-' . $tag;
    expectOk(
        'first request with an idempotency key is accepted',
        fn() => stk($pdo, $orgA, $clientA1, ['idempotency_key' => $idemKey])
    );
    expectRejected(
        'same idempotency key for the same client is rejected',
        ['uq_stk_client_idempotency'],
        fn() => stk($pdo, $orgA, $clientA1, ['idempotency_key' => $idemKey])
    );
    expectOk(
        'same idempotency key for a different client is allowed',
        fn() => stk($pdo, $orgA, $clientA2, ['idempotency_key' => $idemKey])
    );

    expectOk('many stk requests may have no checkout id yet', function () use ($pdo, $orgA, $clientA1) {
        stk($pdo, $orgA, $clientA1);
        stk($pdo, $orgA, $clientA1);
    });
    $checkoutId = 'ws_CO_' . $tag;
    expectOk(
        'first checkout request id is accepted',
        fn() => stk($pdo, $orgA, $clientA1, ['checkout_request_id' => $checkoutId])
    );
    expectRejected(
        'duplicate checkout request id is rejected',
        ['uq_stk_checkout_request_id'],
        fn() => stk($pdo, $orgA, $clientA1, ['checkout_request_id' => $checkoutId])
    );
    expectRejected('duplicate callback token is rejected', ['uq_stk_callback_token'], function () use ($pdo, $orgA, $clientA1) {
        $token = bin2hex(random_bytes(32));
        stk($pdo, $orgA, $clientA1, ['callback_token' => $token]);
        stk($pdo, $orgA, $clientA1, ['callback_token' => $token]);
    });

    expectRejected(
        'a second transaction for the same stk request is rejected',
        ['uq_transactions_stk_request'],
        function () use ($pdo, $orgA, $clientA1, &$stkA1) {
            txn($pdo, $orgA, $clientA1, $stkA1);
        }
    );

    $receipt = 'R' . strtoupper(bin2hex(random_bytes(4)));
    expectOk('transactions without a receipt number can repeat (unfinished payments)', function () use ($pdo, $orgA, $clientA1) {
        txn($pdo, $orgA, $clientA1, stk($pdo, $orgA, $clientA1));
        txn($pdo, $orgA, $clientA1, stk($pdo, $orgA, $clientA1));
    });
    expectOk('first transaction with a receipt number is accepted', function () use ($pdo, $orgA, $clientA1, $receipt) {
        txn($pdo, $orgA, $clientA1, stk($pdo, $orgA, $clientA1), ['receipt_number' => $receipt]);
    });
    expectRejected(
        'duplicate Safaricom receipt number is rejected',
        ['uq_transactions_receipt'],
        function () use ($pdo, $orgA, $clientA1, $receipt) {
            txn($pdo, $orgA, $clientA1, stk($pdo, $orgA, $clientA1), ['receipt_number' => $receipt]);
        }
    );

    // ---------------------------------------------------------- 8. deletion safety
    expectRejected(
        'a client with payments cannot be deleted',
        ['foreign key constraint fails'],
        fn() => $pdo->exec("DELETE FROM clients WHERE id = {$clientA1}")
    );
    expectRejected(
        'an organization with clients cannot be deleted',
        ['foreign key constraint fails'],
        fn() => $pdo->exec("DELETE FROM organizations WHERE id = {$orgA}")
    );

    // ------------------------------------------------- 9. sessions and login attempts
    expectOk('a session can be stored for a user', function () use ($pdo, $userA) {
        insert($pdo, 'sessions', [
            'id' => hash('sha256', random_bytes(16)),
            'user_id' => $userA,
            'payload' => 'x',
            'expires_at' => date('Y-m-d H:i:s', time() + 3600),
        ]);
    });
    expectRejected('a session cannot belong to a user that does not exist', ['fk_sessions_user'], function () use ($pdo) {
        insert($pdo, 'sessions', [
            'id' => hash('sha256', random_bytes(16)),
            'user_id' => 999999999,
            'payload' => 'x',
            'expires_at' => date('Y-m-d H:i:s', time() + 3600),
        ]);
    });
    expectOk('a login attempt can be recorded', fn() => insert($pdo, 'login_attempts', [
        'email' => "ua-{$tag}@example.invalid",
        'ip_address' => '203.0.113.7',
    ]));
} finally {
    // ------------------------------------------------------------- cleanup
    $in = fn(array $ids) => $ids === [] ? '0' : implode(',', array_map('intval', $ids));
    $orgs = $in($created['orgs']);
    $users = $in($created['users']);
    $roles = $in($created['roles']);

    foreach (
        [
            "DELETE FROM webhook_deliveries WHERE organization_id IN ({$orgs})",
            "DELETE FROM merchant_webhooks WHERE organization_id IN ({$orgs})",
            "DELETE FROM callbacks WHERE organization_id IN ({$orgs}) OR (organization_id IS NULL AND payload_hash = '" . str_repeat('a', 64) . "' AND raw_payload = '{}')",
            "DELETE FROM transactions WHERE organization_id IN ({$orgs})",
            "DELETE FROM stk_requests WHERE organization_id IN ({$orgs})",
            "DELETE FROM sessions WHERE user_id IN ({$users})",
            "DELETE FROM user_roles WHERE user_id IN ({$users})",
            "DELETE FROM users WHERE id IN ({$users})",
            "DELETE FROM roles WHERE id IN ({$roles})",
            "DELETE FROM clients WHERE organization_id IN ({$orgs})",
            "DELETE FROM organizations WHERE id IN ({$orgs})",
            "DELETE FROM login_attempts WHERE email LIKE '%-{$tag}@example.invalid'",
        ] as $sql
    ) {
        try {
            $pdo->exec($sql);
        } catch (Throwable $e) {
            echo 'cleanup warning: ' . substr($e->getMessage(), 0, 160) . "\n";
        }
    }
}

echo $failures === 0 ? "\nAll tests passed.\n" : "\n{$failures} test(s) failed.\n";
exit($failures === 0 ? 0 : 1);
