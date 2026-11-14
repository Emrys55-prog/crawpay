<?php

declare(strict_types=1);

namespace App\Services\Security;

use RuntimeException;

/**
 * Thrown for any encryption, decryption or key-configuration failure.
 *
 * Messages are deliberately generic: they must never contain plaintext,
 * ciphertext, keys or contexts, because exceptions end up in logs.
 */
final class EncryptionException extends RuntimeException {}
