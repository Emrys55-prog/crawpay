<?php

declare(strict_types=1);

/**
 * Integration test for OrganizationCredentialService against a REAL database.
 * Run it against your development database only (never production): it creates
 * two throw-away organizations and deletes them when it finishes.
 *
 * Needs these environment variables (same names as your .env):
 *   DB_HOST, DB_PORT, DB_DATABASE, DB_USERNAME, DB_PASSWORD
 *
 * Run from the project root:   php tests/Feature/OrganizationCredentialServiceTest.php
 */

require_once __DIR__ . '/../../app/Services/Security/EncryptionException.php';
require_once __DIR__ . '/../../app/Services/Security/EncryptionService.php';
require_once __DIR__ . '/../../app/Services/Mpesa/OrganizationCredentialService.php';

use App\Services\Mpesa\OrganizationCredentialService;
use App\Services\Security\EncryptionException;
use App\Services\Security\EncryptionService;

$failures = 0;

function test(string $name, callable $fn): void
{
    global $failures;
    try {
        $fn();
        echo "PASS  {$name}\n";
    } catch (Throwable $e) {
        $failures++;
        echo "FAIL  {$name}  ->  " . get_class($e) . ': ' . $e->getMessage() . "\n";
    }
}

function assertTrue(bool $condition, string $message = 'Assertion failed'): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function assertThrows(string $class, callable $fn): void
{
    try {
        $fn();
    } catch (Throwable $e) {
        if ($e instanceof $class) {
            return;
        }
        throw new RuntimeException("Expected {$class}, got " . get_class($e));
    }
    throw new RuntimeException("Expected {$class}, nothing was thrown");
}

$dsn = sprintf(
    'mysql:host=%s;port=%s;dbname=%s;charset=utf8mb4',
    getenv('DB_HOST') ?: '127.0.0.1',
    getenv('DB_PORT') ?: '3306',
    getenv('DB_DATABASE') ?: ''
);
$pdo = new PDO($dsn, getenv('DB_USERNAME') ?: 'root', getenv('DB_PASSWORD') ?: '', [
    PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
]);

$key1 = EncryptionService::generateKey();
$key2 = EncryptionService::generateKey();
$svc = new OrganizationCredentialService($pdo, new EncryptionService([1 => $key1], 1));

// Two throw-away organizations
$tag = bin2hex(random_bytes(4));
$orgIds = [];
foreach (['A', 'B'] as $label) {
    $pdo->prepare('INSERT INTO organizations (name, contact_email) VALUES (?, ?)')
        ->execute(["__test_org_{$label}_{$tag}", "test-{$label}-{$tag}@example.invalid"]);
    $orgIds[$label] = (int) $pdo->lastInsertId();
}
[$orgA, $orgB] = [$orgIds['A'], $orgIds['B']];

try {
    $svc->save($orgA, 'production', '174379', '123456', 'CustomerBuyGoodsOnline', 'keyA-ABCD1234', 'secretA-value', 'passkeyA-value');
    $svc->save($orgB, 'production', '555555', '654321', 'CustomerPayBillOnline', 'keyB-WXYZ9876', 'secretB-value', 'passkeyB-value');

    test('getForDaraja returns the original credentials', function () use ($svc, $orgA) {
        $c = $svc->getForDaraja($orgA, 'production');
        assertTrue($c['consumer_key'] === 'keyA-ABCD1234');
        assertTrue($c['consumer_secret'] === 'secretA-value');
        assertTrue($c['passkey'] === 'passkeyA-value');
        assertTrue($c['shortcode'] === '174379' && $c['till_number'] === '123456');
        assertTrue($c['transaction_type'] === 'CustomerBuyGoodsOnline');
    });

    test('secrets are not stored in plain text', function () use ($pdo, $orgA) {
        $row = $pdo->query("SELECT * FROM organization_credentials WHERE organization_id = {$orgA}")->fetch(PDO::FETCH_ASSOC);
        $all = implode('|', array_map('strval', $row));
        foreach (['keyA-ABCD1234', 'secretA-value', 'passkeyA-value'] as $plain) {
            assertTrue(!str_contains($all, $plain), "plain value '{$plain}' found in the database row");
        }
        assertTrue(str_starts_with($row['consumer_secret_enc'], 'v1:'));
    });

    test('getMasked exposes no secrets', function () use ($svc, $orgA) {
        $m = $svc->getMasked($orgA, 'production');
        assertTrue($m['consumer_key'] === '****1234');
        $dump = json_encode($m);
        assertTrue(!str_contains($dump, 'secretA-value') && !str_contains($dump, 'passkeyA-value'));
        assertTrue(!str_contains($dump, 'keyA-ABCD1234'));
    });

    test('an organization with no credentials cannot read another organization\'s', function () use ($svc, $pdo, $tag) {
        $pdo->prepare('INSERT INTO organizations (name, contact_email) VALUES (?, ?)')
            ->execute(["__test_org_C_{$tag}", "test-C-{$tag}@example.invalid"]);
        $orgC = (int) $pdo->lastInsertId();
        try {
            assertThrows(RuntimeException::class, fn() => $svc->getForDaraja($orgC, 'production'));
            assertTrue($svc->getMasked($orgC, 'production') === null);
        } finally {
            $pdo->exec("DELETE FROM organizations WHERE id = {$orgC}");
        }
    });

    test('ciphertext copied into another organization\'s row will not decrypt', function () use ($svc, $pdo, $orgA, $orgB) {
        $pdo->exec("CREATE TEMPORARY TABLE _bak AS SELECT consumer_secret_enc FROM organization_credentials WHERE organization_id = {$orgB}");
        $pdo->exec(
            "UPDATE organization_credentials SET consumer_secret_enc =
                (SELECT consumer_secret_enc FROM (SELECT consumer_secret_enc FROM organization_credentials WHERE organization_id = {$orgA}) t)
              WHERE organization_id = {$orgB}"
        );
        try {
            assertThrows(EncryptionException::class, fn() => $svc->getForDaraja($orgB, 'production'));
        } finally {
            $pdo->exec("UPDATE organization_credentials SET consumer_secret_enc = (SELECT consumer_secret_enc FROM _bak) WHERE organization_id = {$orgB}");
            $pdo->exec('DROP TEMPORARY TABLE _bak');
        }
        assertTrue($svc->getForDaraja($orgB, 'production')['consumer_secret'] === 'secretB-value', 'row B should be restored');
    });

    test('saving again replaces the credentials (one row per org and environment)', function () use ($svc, $pdo, $orgA) {
        $svc->save($orgA, 'production', '174379', '123456', 'CustomerBuyGoodsOnline', 'keyA-NEW00009', 'secretA-new', 'passkeyA-new');
        $count = (int) $pdo->query("SELECT COUNT(*) FROM organization_credentials WHERE organization_id = {$orgA} AND environment = 'production'")->fetchColumn();
        assertTrue($count === 1, "expected 1 row, found {$count}");
        assertTrue($svc->getForDaraja($orgA, 'production')['consumer_secret'] === 'secretA-new');
        assertTrue($svc->getMasked($orgA, 'production')['consumer_key'] === '****0009');
    });

    test('sandbox and production are stored separately', function () use ($svc, $orgA) {
        $svc->save($orgA, 'sandbox', '174379', '174379', 'CustomerPayBillOnline', 'sbxkey-1111', 'sbxsecret', 'sbxpasskey');
        assertTrue($svc->getForDaraja($orgA, 'sandbox')['consumer_secret'] === 'sbxsecret');
        assertTrue($svc->getForDaraja($orgA, 'production')['consumer_secret'] === 'secretA-new');
    });

    test('inactive credentials are not returned', function () use ($svc, $pdo, $orgB) {
        $pdo->exec("UPDATE organization_credentials SET is_active = 0 WHERE organization_id = {$orgB}");
        assertThrows(RuntimeException::class, fn() => $svc->getForDaraja($orgB, 'production'));
        $pdo->exec("UPDATE organization_credentials SET is_active = 1 WHERE organization_id = {$orgB}");
    });

    test('invalid input is rejected', function () use ($svc, $orgA) {
        assertThrows(InvalidArgumentException::class, fn() => $svc->save($orgA, 'staging', '174379', '123456', 'CustomerBuyGoodsOnline', 'k', 's', 'p'));
        assertThrows(InvalidArgumentException::class, fn() => $svc->save($orgA, 'sandbox', '174379', '123456', 'Bogus', 'k', 's', 'p'));
        assertThrows(InvalidArgumentException::class, fn() => $svc->save($orgA, 'sandbox', 'abc', '123456', 'CustomerBuyGoodsOnline', 'k', 's', 'p'));
        assertThrows(InvalidArgumentException::class, fn() => $svc->save($orgA, 'sandbox', '174379', '123456', 'CustomerBuyGoodsOnline', '', 's', 'p'));
        assertThrows(InvalidArgumentException::class, fn() => $svc->getForDaraja($orgA, 'staging'));
    });

    test('key rotation re-encrypts rows and everything still works on the new key', function () use ($pdo, $key1, $key2, $orgA, $orgB) {
        $rotating = new OrganizationCredentialService($pdo, new EncryptionService([1 => $key1, 2 => $key2], 2));
        $total = 0;
        while (($n = $rotating->rotateEncryptionKeys(1)) > 0) {
            $total += $n;
        }
        assertTrue($total >= 3, "expected at least 3 rows rotated, got {$total}");
        $old = (int) $pdo->query("SELECT COUNT(*) FROM organization_credentials WHERE organization_id IN ({$orgA}, {$orgB}) AND key_version <> 2")->fetchColumn();
        assertTrue($old === 0, 'some rows are still on the old key version');

        // The old key can now be retired: a service holding ONLY key 2 reads everything.
        $onlyNew = new OrganizationCredentialService($pdo, new EncryptionService([2 => $key2], 2));
        assertTrue($onlyNew->getForDaraja($orgA, 'production')['consumer_secret'] === 'secretA-new');
        assertTrue($onlyNew->getForDaraja($orgB, 'production')['passkey'] === 'passkeyB-value');
        assertTrue($rotating->rotateEncryptionKeys() === 0, 'a second rotation should find nothing to do');
    });
} finally {
    // Always remove the throw-away data.
    $pdo->exec("DELETE FROM organization_credentials WHERE organization_id IN ({$orgA}, {$orgB})");
    $pdo->exec("DELETE FROM organizations WHERE id IN ({$orgA}, {$orgB})");
}

echo $failures === 0 ? "\nAll tests passed.\n" : "\n{$failures} test(s) failed.\n";
exit($failures === 0 ? 0 : 1);
