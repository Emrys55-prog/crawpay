<?php

declare(strict_types=1);

namespace App\Services\Security;

/**
 * Reversible encryption for secrets that must be stored in the database
 * (Daraja consumer key/secret, passkey, webhook signing secrets).
 *
 * Design:
 *  - Algorithm: XChaCha20-Poly1305 (authenticated encryption, libsodium).
 *    Tampering with a stored value makes decryption fail.
 *  - A fresh random 24-byte nonce is generated for every encryption.
 *  - Every value is bound to a "context" (organization + environment + field)
 *    through the AEAD additional data. A ciphertext copied to another
 *    organization or field refuses to decrypt.
 *  - Keys are versioned. The version is stored inside each payload, so old
 *    values stay readable while new writes use the current key.
 *
 * Payload format:  v<version>:<base64(nonce . ciphertext)>
 *
 * Key format (in .env):  base64:<base64 of 32 random bytes>
 */
final class EncryptionService
{
    private const KEY_BYTES = SODIUM_CRYPTO_AEAD_XCHACHA20POLY1305_IETF_KEYBYTES;     // 32
    private const NONCE_BYTES = SODIUM_CRYPTO_AEAD_XCHACHA20POLY1305_IETF_NPUBBYTES;  // 24
    private const TAG_BYTES = SODIUM_CRYPTO_AEAD_XCHACHA20POLY1305_IETF_ABYTES;       // 16

    /** @var array<int, string> raw binary keys, indexed by key version */
    private array $keys = [];

    /**
     * @param array<int, string> $encodedKeys  version => "base64:..." key string
     * @param int                $currentVersion version used for all new encryption
     */
    public function __construct(array $encodedKeys, private readonly int $currentVersion)
    {
        if (!extension_loaded('sodium')) {
            throw new EncryptionException('The sodium PHP extension is required.');
        }

        if ($encodedKeys === []) {
            throw new EncryptionException('No encryption keys are configured.');
        }

        foreach ($encodedKeys as $version => $encodedKey) {
            if (!is_int($version) || $version < 1) {
                throw new EncryptionException('Encryption key versions must be positive integers.');
            }
            $this->keys[$version] = self::decodeKey((string) $encodedKey);
        }

        if (!isset($this->keys[$currentVersion])) {
            throw new EncryptionException('The current encryption key version has no key configured.');
        }
    }

    /**
     * Build the service from environment variables:
     *   ENCRYPTION_CURRENT_VERSION=1
     *   ENCRYPTION_KEY_1=base64:...
     *   ENCRYPTION_KEY_2=base64:...   (only while rotating)
     *
     * @param array<string, mixed>|null $env defaults to getenv() merged with $_ENV
     */
    public static function fromEnvironment(?array $env = null): self
    {
        $env ??= array_merge(getenv(), $_ENV);

        $keys = [];
        foreach ($env as $name => $value) {
            if (is_string($name) && is_string($value) && preg_match('/^ENCRYPTION_KEY_(\d+)$/', $name, $m) === 1) {
                $keys[(int) $m[1]] = $value;
            }
        }

        $current = $env['ENCRYPTION_CURRENT_VERSION'] ?? null;
        if (!is_string($current) || preg_match('/^\d+$/', $current) !== 1) {
            throw new EncryptionException('ENCRYPTION_CURRENT_VERSION is missing or invalid.');
        }

        return new self($keys, (int) $current);
    }

    /** Generate a new key string to paste into .env. */
    public static function generateKey(): string
    {
        return 'base64:' . base64_encode(random_bytes(self::KEY_BYTES));
    }

    /**
     * Build the context string that binds a ciphertext to its owner.
     * The organization ID must come from trusted server-side state.
     */
    public static function context(int $organizationId, string $environment, string $field): string
    {
        if (
            $organizationId < 1
            || preg_match('/^[a-z0-9_]+$/', $environment) !== 1
            || preg_match('/^[a-z0-9_]+$/', $field) !== 1
        ) {
            throw new EncryptionException('Invalid encryption context.');
        }

        return sprintf('org=%d;env=%s;field=%s', $organizationId, $environment, $field);
    }

    public function currentVersion(): int
    {
        return $this->currentVersion;
    }

    public function encrypt(string $plaintext, string $context): string
    {
        if ($plaintext === '') {
            throw new EncryptionException('Refusing to encrypt an empty value.');
        }

        $nonce = random_bytes(self::NONCE_BYTES);
        $ciphertext = sodium_crypto_aead_xchacha20poly1305_ietf_encrypt(
            $plaintext,
            $context,
            $nonce,
            $this->keys[$this->currentVersion]
        );

        return sprintf('v%d:%s', $this->currentVersion, base64_encode($nonce . $ciphertext));
    }

    public function decrypt(string $payload, string $context): string
    {
        [$version, $raw] = $this->parse($payload);

        if (strlen($raw) < self::NONCE_BYTES + self::TAG_BYTES) {
            throw new EncryptionException('Stored value is malformed.');
        }

        $nonce = substr($raw, 0, self::NONCE_BYTES);
        $ciphertext = substr($raw, self::NONCE_BYTES);

        $plaintext = sodium_crypto_aead_xchacha20poly1305_ietf_decrypt(
            $ciphertext,
            $context,
            $nonce,
            $this->keys[$version]
        );

        if ($plaintext === false) {
            // Wrong key, wrong context, or modified data: deliberately not distinguished.
            throw new EncryptionException('Decryption failed.');
        }

        return $plaintext;
    }

    /** Key version a stored payload was encrypted with. */
    public function versionOf(string $payload): int
    {
        return $this->parse($payload)[0];
    }

    public function needsRotation(string $payload): bool
    {
        return $this->versionOf($payload) !== $this->currentVersion;
    }

    /** Decrypt with the payload's own key version, encrypt again with the current one. */
    public function reencrypt(string $payload, string $context): string
    {
        $plaintext = $this->decrypt($payload, $context);

        try {
            return $this->encrypt($plaintext, $context);
        } finally {
            sodium_memzero($plaintext);
        }
    }

    /**
     * @return array{0: int, 1: string} [key version, raw nonce+ciphertext bytes]
     */
    private function parse(string $payload): array
    {
        if (preg_match('/^v(\d+):([A-Za-z0-9+\/]+={0,2})$/', $payload, $m) !== 1) {
            throw new EncryptionException('Stored value is malformed.');
        }

        $version = (int) $m[1];
        if (!isset($this->keys[$version])) {
            throw new EncryptionException('Stored value uses an unknown key version.');
        }

        $raw = base64_decode($m[2], true);
        if ($raw === false) {
            throw new EncryptionException('Stored value is malformed.');
        }

        return [$version, $raw];
    }

    private static function decodeKey(string $encoded): string
    {
        if (!str_starts_with($encoded, 'base64:')) {
            throw new EncryptionException('Encryption keys must start with "base64:".');
        }

        $raw = base64_decode(substr($encoded, 7), true);
        if ($raw === false || strlen($raw) !== self::KEY_BYTES) {
            throw new EncryptionException('Encryption key must be 32 random bytes, base64 encoded.');
        }

        return $raw;
    }
}
