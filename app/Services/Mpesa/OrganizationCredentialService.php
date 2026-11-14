<?php

declare(strict_types=1);

namespace App\Services\Mpesa;

use App\Services\Security\EncryptionService;
use InvalidArgumentException;
use PDO;
use RuntimeException;

/**
 * Stores and retrieves each organization's Daraja credentials.
 *
 * Rules this class enforces:
 *  - Secrets are encrypted before they touch the database.
 *  - The organization ID is always a parameter supplied by trusted server-side
 *    code (the authenticated user or merchant), never read from request input here.
 *  - getForDaraja() is the ONLY method that returns plain secrets. Call it from
 *    the Daraja/STK service at the moment of the API call and nowhere else.
 *  - Dashboards use getMasked(), which never decrypts anything.
 *
 * Expects a PDO connection with ERRMODE_EXCEPTION.
 */
final class OrganizationCredentialService
{
    public const ENVIRONMENTS = ['sandbox', 'production'];
    public const TRANSACTION_TYPES = ['CustomerBuyGoodsOnline', 'CustomerPayBillOnline'];

    public function __construct(
        private readonly PDO $pdo,
        private readonly EncryptionService $encryption
    ) {}

    /**
     * Create or replace the credentials for one organization and environment.
     * Replace-only: there is no "edit one secret" path.
     */
    public function save(
        int $organizationId,
        string $environment,
        string $shortcode,
        string $tillNumber,
        string $transactionType,
        string $consumerKey,
        string $consumerSecret,
        string $passkey,
        ?int $createdBy = null
    ): void {
        $this->assertEnvironment($environment);

        if (!in_array($transactionType, self::TRANSACTION_TYPES, true)) {
            throw new InvalidArgumentException('Unsupported transaction type.');
        }
        foreach (['shortcode' => $shortcode, 'till number' => $tillNumber] as $label => $value) {
            if (preg_match('/^\d{5,10}$/', $value) !== 1) {
                throw new InvalidArgumentException("Invalid {$label}.");
            }
        }
        if ($consumerKey === '' || $consumerSecret === '' || $passkey === '') {
            throw new InvalidArgumentException('Consumer key, consumer secret and passkey are required.');
        }

        $params = [
            ':organization_id'     => $organizationId,
            ':environment'         => $environment,
            ':shortcode'           => $shortcode,
            ':till_number'         => $tillNumber,
            ':transaction_type'    => $transactionType,
            ':consumer_key_enc'    => $this->encryptField($organizationId, $environment, 'consumer_key', $consumerKey),
            ':consumer_secret_enc' => $this->encryptField($organizationId, $environment, 'consumer_secret', $consumerSecret),
            ':passkey_enc'         => $this->encryptField($organizationId, $environment, 'passkey', $passkey),
            ':consumer_key_hint'   => substr($consumerKey, -4),
            ':key_version'         => $this->encryption->currentVersion(),
        ];

        // Look up first, then UPDATE or INSERT. This works the same on MySQL 8 and
        // MariaDB (the "INSERT ... ON DUPLICATE KEY UPDATE ... VALUES()" form is
        // deprecated in MySQL 8 and the newer alias form is not understood by MariaDB).
        // If two requests create the same brand-new row at the same moment, the
        // unique key makes the second one fail with a duplicate-key error; the caller
        // can simply retry.
        $ownsTransaction = !$this->pdo->inTransaction();
        if ($ownsTransaction) {
            $this->pdo->beginTransaction();
        }

        try {
            $find = $this->pdo->prepare(
                'SELECT id FROM organization_credentials
                  WHERE organization_id = :organization_id AND environment = :environment
                    FOR UPDATE'
            );
            $find->execute([':organization_id' => $organizationId, ':environment' => $environment]);
            $existingId = $find->fetchColumn();

            if ($existingId !== false) {
                $params[':id'] = (int) $existingId;
                $this->pdo->prepare(
                    'UPDATE organization_credentials
                        SET shortcode = :shortcode, till_number = :till_number,
                            transaction_type = :transaction_type,
                            consumer_key_enc = :consumer_key_enc,
                            consumer_secret_enc = :consumer_secret_enc,
                            passkey_enc = :passkey_enc,
                            consumer_key_hint = :consumer_key_hint,
                            key_version = :key_version,
                            is_active = 1,
                            rotated_at = CURRENT_TIMESTAMP
                      WHERE id = :id
                        AND organization_id = :organization_id
                        AND environment = :environment'
                )->execute($params);
            } else {
                $params[':created_by'] = $createdBy;
                $this->pdo->prepare(
                    'INSERT INTO organization_credentials
                        (organization_id, environment, shortcode, till_number, transaction_type,
                         consumer_key_enc, consumer_secret_enc, passkey_enc, consumer_key_hint,
                         key_version, is_active, created_by)
                     VALUES
                        (:organization_id, :environment, :shortcode, :till_number, :transaction_type,
                         :consumer_key_enc, :consumer_secret_enc, :passkey_enc, :consumer_key_hint,
                         :key_version, 1, :created_by)'
                )->execute($params);
            }

            if ($ownsTransaction) {
                $this->pdo->commit();
            }
        } catch (\Throwable $e) {
            if ($ownsTransaction && $this->pdo->inTransaction()) {
                $this->pdo->rollBack();
            }
            throw $e;
        }

        // TODO (when audit_logs exists): record "credentials saved" with actor,
        // organization and environment. Never include any secret value.
    }

    /**
     * Safe view for dashboards. No secret is decrypted or returned.
     *
     * @return array<string, mixed>|null
     */
    public function getMasked(int $organizationId, string $environment): ?array
    {
        $this->assertEnvironment($environment);

        $stmt = $this->pdo->prepare(
            'SELECT environment, shortcode, till_number, transaction_type, consumer_key_hint,
                    is_active, rotated_at, updated_at
               FROM organization_credentials
              WHERE organization_id = :organization_id AND environment = :environment'
        );
        $stmt->execute([':organization_id' => $organizationId, ':environment' => $environment]);
        $row = $stmt->fetch(PDO::FETCH_ASSOC);

        if ($row === false) {
            return null;
        }

        $row['consumer_key'] = '****' . $row['consumer_key_hint'];
        unset($row['consumer_key_hint']);

        return $row;
    }

    /**
     * Plain credentials for a Daraja call. Do not log, cache or return the result.
     *
     * @return array{shortcode: string, till_number: string, transaction_type: string,
     *               consumer_key: string, consumer_secret: string, passkey: string}
     */
    public function getForDaraja(int $organizationId, string $environment): array
    {
        $this->assertEnvironment($environment);

        $stmt = $this->pdo->prepare(
            'SELECT shortcode, till_number, transaction_type,
                    consumer_key_enc, consumer_secret_enc, passkey_enc
               FROM organization_credentials
              WHERE organization_id = :organization_id
                AND environment = :environment
                AND is_active = 1'
        );
        $stmt->execute([':organization_id' => $organizationId, ':environment' => $environment]);
        $row = $stmt->fetch(PDO::FETCH_ASSOC);

        if ($row === false) {
            throw new RuntimeException('No active M-Pesa credentials for this organization and environment.');
        }

        return [
            'shortcode'        => $row['shortcode'],
            'till_number'      => $row['till_number'],
            'transaction_type' => $row['transaction_type'],
            'consumer_key'     => $this->decryptField($organizationId, $environment, 'consumer_key', $row['consumer_key_enc']),
            'consumer_secret'  => $this->decryptField($organizationId, $environment, 'consumer_secret', $row['consumer_secret_enc']),
            'passkey'          => $this->decryptField($organizationId, $environment, 'passkey', $row['passkey_enc']),
        ];
    }

    /**
     * Re-encrypt rows still on an old key version with the current key.
     * Call repeatedly (e.g. from a CLI task) until it returns 0.
     *
     * @return int number of rows re-encrypted in this batch
     */
    public function rotateEncryptionKeys(int $batchSize = 100): int
    {
        $ownsTransaction = !$this->pdo->inTransaction();
        if ($ownsTransaction) {
            $this->pdo->beginTransaction();
        }

        try {
            $stmt = $this->pdo->prepare(
                'SELECT id, organization_id, environment,
                        consumer_key_enc, consumer_secret_enc, passkey_enc
                   FROM organization_credentials
                  WHERE key_version <> :current
                  ORDER BY id
                  LIMIT ' . max(1, $batchSize) . '
                    FOR UPDATE'
            );
            $stmt->execute([':current' => $this->encryption->currentVersion()]);
            $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);

            $update = $this->pdo->prepare(
                'UPDATE organization_credentials
                    SET consumer_key_enc = :ck, consumer_secret_enc = :cs, passkey_enc = :pk,
                        key_version = :version, rotated_at = CURRENT_TIMESTAMP
                  WHERE id = :id'
            );

            foreach ($rows as $row) {
                $org = (int) $row['organization_id'];
                $env = (string) $row['environment'];

                $update->execute([
                    ':ck'      => $this->encryption->reencrypt($row['consumer_key_enc'], EncryptionService::context($org, $env, 'consumer_key')),
                    ':cs'      => $this->encryption->reencrypt($row['consumer_secret_enc'], EncryptionService::context($org, $env, 'consumer_secret')),
                    ':pk'      => $this->encryption->reencrypt($row['passkey_enc'], EncryptionService::context($org, $env, 'passkey')),
                    ':version' => $this->encryption->currentVersion(),
                    ':id'      => $row['id'],
                ]);
            }

            if ($ownsTransaction) {
                $this->pdo->commit();
            }

            return count($rows);
        } catch (\Throwable $e) {
            if ($ownsTransaction && $this->pdo->inTransaction()) {
                $this->pdo->rollBack();
            }
            throw $e;
        }
    }

    private function encryptField(int $organizationId, string $environment, string $field, string $value): string
    {
        return $this->encryption->encrypt($value, EncryptionService::context($organizationId, $environment, $field));
    }

    private function decryptField(int $organizationId, string $environment, string $field, string $payload): string
    {
        return $this->encryption->decrypt($payload, EncryptionService::context($organizationId, $environment, $field));
    }

    private function assertEnvironment(string $environment): void
    {
        if (!in_array($environment, self::ENVIRONMENTS, true)) {
            throw new InvalidArgumentException('Invalid environment.');
        }
    }
}
