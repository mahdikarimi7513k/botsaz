<?php
// Platform helper: verify Faoxima schema + seeded administrator exist.
// Exits 0 only when the `admin` table has an administrator row and the core
// `setting` table exists. Used by the entrypoint after each migration pass.
chdir('/var/www/faoxima');
require_once '/var/www/faoxima/config.php';

$dbname = $GLOBALS['dbname'] ?? '';
$user   = $GLOBALS['usernamedb'] ?? '';
$pass   = $GLOBALS['passworddb'] ?? '';
$host   = $GLOBALS['dbhost'] ?? 'localhost';
if ($dbname === '' || $user === '') {
    fwrite(STDERR, "[platform] verify: DB credentials empty in config.php\n");
    exit(2);
}
try {
    $pdo = new PDO('mysql:host=' . $host . ';dbname=' . $dbname . ';charset=utf8mb4', (string)$user, (string)$pass, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $hasAdminTable = (bool)$pdo->query("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'admin'")->fetchColumn();
    $hasSettingTable = (bool)$pdo->query("SELECT 1 FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'setting'")->fetchColumn();
    if (!$hasAdminTable || !$hasSettingTable) {
        fwrite(STDERR, "[platform] verify: core tables missing (admin=" . ($hasAdminTable ? 'yes' : 'no') . ", setting=" . ($hasSettingTable ? 'yes' : 'no') . ")\n");
        exit(1);
    }
    $admins = (int)$pdo->query("SELECT COUNT(*) FROM admin WHERE rule = 'administrator'")->fetchColumn();
    if ($admins < 1) {
        fwrite(STDERR, "[platform] verify: no administrator row in admin table\n");
        exit(1);
    }
    echo "[platform] install verified (administrators: {$admins})\n";
    exit(0);
} catch (Throwable $e) {
    fwrite(STDERR, "[platform] verify failed: " . $e->getMessage() . "\n");
    exit(1);
}
