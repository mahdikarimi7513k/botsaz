<?php
// Platform helper: wait until the customer MariaDB accepts our credentials.
// Exits 0 when PDO can SELECT 1, 1 after the timeout. Secrets never printed.
chdir('/var/www/faoxima');
require_once '/var/www/faoxima/config.php';

$dbname = $GLOBALS['dbname'] ?? '';
$user   = $GLOBALS['usernamedb'] ?? '';
$pass   = $GLOBALS['passworddb'] ?? '';
$host   = $GLOBALS['dbhost'] ?? 'localhost';
if ($dbname === '' || $user === '') {
    fwrite(STDERR, "[platform] wait-db: DB credentials empty in config.php\n");
    exit(2);
}
$dsn = 'mysql:host=' . $host . ';dbname=' . $dbname . ';charset=utf8mb4';
$deadline = time() + 90;
$attempt = 0;
while (true) {
    $attempt++;
    try {
        $pdo = new PDO($dsn, (string)$user, (string)$pass, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
        $pdo->query('SELECT 1');
        echo "[platform] database ready (attempt {$attempt})\n";
        exit(0);
    } catch (Throwable $e) {
        if (time() >= $deadline) {
            fwrite(STDERR, "[platform] wait-db: database not ready after {$attempt} attempts: " . $e->getMessage() . "\n");
            exit(1);
        }
        sleep(2);
    }
}
