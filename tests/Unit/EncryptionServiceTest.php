<?php

declare(strict_types=1);

/**
 * Plain-PHP tests for EncryptionService (no PHPUnit needed).
 * Run from the project root:   php tests/Unit/EncryptionServiceTest.php
 * Exits with code 1 if any test fails.
 */

require_once __DIR__ . '/../../app/Services/Security/EncryptionException.php';
require_once __DIR__ . '/../../app/Services/Security/EncryptionService.php';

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
        echo "FAIL  {$name}  ->  " . $e->getMessage() . "\n";
    }
}

function assertTrue(bool $condition, string $message = 'Assertion failed'): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function assertThrows(callable $fn, string $message = 'Expected EncryptionException'): void
{
    try {
        $fn();
    } catch (EncryptionException) {
        return;
    }
    throw new RuntimeException($message);
}

$key1 = EncryptionService::generateKey();
$key2 = EncryptionService::generateKey();
$ctx = EncryptionService::context(1, 'production', 'consumer_secret');

test('round trip returns the original value', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    $payload = $svc->encrypt('my-secret-value', $ctx);
    assertTrue($svc->decrypt($payload, $ctx) === 'my-secret-value');
    assertTrue(str_starts_with($payload, 'v1:'), 'payload should carry its key version');
});

test('encrypting the same value twice gives different ciphertexts', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    assertTrue($svc->encrypt('same', $ctx) !== $svc->encrypt('same', $ctx));
});

test('ciphertext does not contain the plaintext', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    assertTrue(!str_contains($svc->encrypt('visible-secret', $ctx), 'visible-secret'));
});

test('another organization cannot decrypt it', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    $payload = $svc->encrypt('secret', $ctx);
    assertThrows(fn() => $svc->decrypt($payload, EncryptionService::context(2, 'production', 'consumer_secret')));
});

test('a different field cannot decrypt it', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    $payload = $svc->encrypt('secret', $ctx);
    assertThrows(fn() => $svc->decrypt($payload, EncryptionService::context(1, 'production', 'passkey')));
});

test('a different environment cannot decrypt it', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    $payload = $svc->encrypt('secret', $ctx);
    assertThrows(fn() => $svc->decrypt($payload, EncryptionService::context(1, 'sandbox', 'consumer_secret')));
});

test('tampered ciphertext is rejected', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    $payload = $svc->encrypt('secret', $ctx);
    [$prefix, $b64] = explode(':', $payload, 2);
    $raw = base64_decode($b64, true);
    $raw[strlen($raw) - 1] = $raw[strlen($raw) - 1] ^ "\x01"; // flip one bit
    assertThrows(fn() => $svc->decrypt($prefix . ':' . base64_encode($raw), $ctx));
});

test('garbage input is rejected', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    assertThrows(fn() => $svc->decrypt('not-a-payload', $ctx));
    assertThrows(fn() => $svc->decrypt('v1:AAAA', $ctx));
});

test('empty values are refused', function () use ($key1, $ctx) {
    $svc = new EncryptionService([1 => $key1], 1);
    assertThrows(fn() => $svc->encrypt('', $ctx));
});

test('key rotation: old values stay readable and re-encrypt to the new key', function () use ($key1, $key2, $ctx) {
    $old = new EncryptionService([1 => $key1], 1);
    $payloadV1 = $old->encrypt('rotate-me', $ctx);

    $new = new EncryptionService([1 => $key1, 2 => $key2], 2);
    assertTrue($new->decrypt($payloadV1, $ctx) === 'rotate-me', 'old value must still decrypt');
    assertTrue($new->needsRotation($payloadV1), 'v1 payload should need rotation');

    $payloadV2 = $new->reencrypt($payloadV1, $ctx);
    assertTrue(str_starts_with($payloadV2, 'v2:'), 'should now carry version 2');
    assertTrue(!$new->needsRotation($payloadV2));
    assertTrue($new->decrypt($payloadV2, $ctx) === 'rotate-me');
});

test('a retired key makes its old values unreadable', function () use ($key1, $key2, $ctx) {
    $old = new EncryptionService([1 => $key1], 1);
    $payloadV1 = $old->encrypt('secret', $ctx);

    $onlyV2 = new EncryptionService([2 => $key2], 2);
    assertThrows(fn() => $onlyV2->decrypt($payloadV1, $ctx));
});

test('bad key configuration is rejected', function () use ($key1) {
    assertThrows(fn() => new EncryptionService([], 1));
    assertThrows(fn() => new EncryptionService([1 => 'base64:' . base64_encode('too-short')], 1));
    assertThrows(fn() => new EncryptionService([1 => 'plain-text-key'], 1));
    assertThrows(fn() => new EncryptionService([1 => $key1], 2)); // current version has no key
});

test('fromEnvironment reads versioned keys', function () use ($key1, $key2, $ctx) {
    $svc = EncryptionService::fromEnvironment([
        'ENCRYPTION_CURRENT_VERSION' => '2',
        'ENCRYPTION_KEY_1' => $key1,
        'ENCRYPTION_KEY_2' => $key2,
    ]);
    assertTrue($svc->currentVersion() === 2);
    assertTrue($svc->decrypt($svc->encrypt('x', $ctx), $ctx) === 'x');
    assertThrows(fn() => EncryptionService::fromEnvironment(['ENCRYPTION_KEY_1' => $key1]));
});

test('context rejects invalid input', function () {
    assertThrows(fn() => EncryptionService::context(0, 'sandbox', 'passkey'));
    assertThrows(fn() => EncryptionService::context(1, 'sand;box', 'passkey'));
    assertThrows(fn() => EncryptionService::context(1, 'sandbox', 'Pass Key'));
});

echo $failures === 0 ? "\nAll tests passed.\n" : "\n{$failures} test(s) failed.\n";
exit($failures === 0 ? 0 : 1);
