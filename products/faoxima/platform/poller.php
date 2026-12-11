<?php
// Platform polling bridge (no-domain / no-tunnel delivery mode).
//
// Telegram normally pushes updates to a public HTTPS webhook URL. In polling
// mode there is no public URL: this loop long-polls getUpdates outbound and
// replays each update to the local Faoxima endpoint (127.0.0.1 nginx ->
// php-fpm), with the exact WebhookAuth secret header a real webhook would
// carry. Faoxima code is untouched; it cannot tell the difference.
//
// Enabled only when FAOXIMA_POLLING=1. In webhook mode it exits 0 at once
// (supervisor `autorestart=unexpected` then leaves it stopped).
// The bot token is never logged (error strings are sanitized).

if (getenv('FAOXIMA_POLLING') !== '1') {
    fwrite(STDOUT, "[poller] disabled (FAOXIMA_POLLING != 1) — webhook mode\n");
    exit(0);
}

$token = (string)(getenv('TELEGRAM_BOT_TOKEN') ?: '');
if ($token === '') {
    fwrite(STDERR, "[poller] FATAL: TELEGRAM_BOT_TOKEN is empty\n");
    exit(1);
}

chdir('/var/www/faoxima');
require_once '/var/www/faoxima/config.php';
$apiKey = (string)($GLOBALS['APIKEY'] ?? '');
if ($apiKey === '') {
    $apiKey = $token;
}
// Must match lib/WebhookAuth.php: hash('sha256', $botToken . '_faoxima_webhook_secret').
// (Do not set TELEGRAM_WEBHOOK_SECRET env in polling mode: php-fpm workers
// run with clear_env, so an env override would desync poller and FPM.)
$secret = hash('sha256', $apiKey . '_faoxima_webhook_secret');
$apiBase = 'https://api.telegram.org/bot' . $token . '/';
$localUrl = 'http://127.0.0.1/faoxima/index.php';
$offsetFile = '/var/www/faoxima/storage/platform-poller-offset.txt';

function poller_log(string $level, string $msg, string $token): void
{
    $msg = str_replace($token, '***', $msg);
    fwrite($level === 'err' ? STDERR : STDOUT, "[poller] {$msg}\n");
}

/** @return array{0:int,1:array} [httpCode, decodedJson] */
function tg_call(string $url, array $params, int $timeout): array
{
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => $params,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT => $timeout,
        CURLOPT_CONNECTTIMEOUT => 10,
    ]);
    $raw = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    $err = curl_error($ch);
    curl_close($ch);
    if ($raw === false || $err !== '') {
        return [0, ['ok' => false, 'description' => 'curl error ' . $err]];
    }
    $decoded = json_decode((string)$raw, true);
    return [$code, is_array($decoded) ? $decoded : ['ok' => false, 'description' => 'invalid JSON from Telegram']];
}

/** @return int http code from local Faoxima */
function local_deliver(string $url, string $jsonBody, string $secret): int
{
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_POST => true,
        CURLOPT_POSTFIELDS => $jsonBody,
        CURLOPT_HTTPHEADER => [
            'Content-Type: application/json',
            'X-Telegram-Bot-Api-Secret-Token: ' . $secret,
        ],
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_TIMEOUT => 300,
        CURLOPT_CONNECTTIMEOUT => 10,
    ]);
    curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
    curl_close($ch);
    return $code;
}

$offset = 0;
if (is_file($offsetFile)) {
    $offset = (int)trim((string)file_get_contents($offsetFile));
}

// Polling and webhooks are mutually exclusive in Telegram: make sure no
// webhook is registered for this token, otherwise getUpdates conflicts (409).
[$delCode, $delData] = tg_call($apiBase . 'deleteWebhook', ['drop_pending_updates' => 'false'], 20);
if (!empty($delData['ok'])) {
    poller_log('out', 'deleteWebhook ok — polling mode active', $token);
} else {
    poller_log('err', 'deleteWebhook failed (http ' . $delCode . '): ' . (string)($delData['description'] ?? '?') . ' — continuing anyway', $token);
}

poller_log('out', 'polling loop started (offset ' . $offset . ')', $token);
$failStreak = 0;

while (true) {
    [$code, $data] = tg_call($apiBase . 'getUpdates', [
        'offset' => $offset,
        'timeout' => 30,
        'limit' => 100,
    ], 45);

    if ($code !== 200 || empty($data['ok'])) {
        $desc = (string)($data['description'] ?? ('http ' . $code));
        $isConflict = ($code === 409) || (stripos($desc, 'Conflict') !== false);
        $sleep = $isConflict ? 15 : (int)min(30, 2 * max(1, $failStreak));
        $failStreak++;
        poller_log('err', 'getUpdates failed (http ' . $code . '): ' . $desc . ' — retry in ' . $sleep . 's' . ($isConflict ? ' (409: same token polling/webhook elsewhere?)' : ''), $token);
        sleep($sleep);
        continue;
    }
    $failStreak = 0;

    foreach (($data['result'] ?? []) as $update) {
        $updateId = (int)($update['update_id'] ?? 0);
        $localCode = local_deliver($localUrl, json_encode($update), $secret);
        if ($localCode >= 200 && $localCode < 300) {
            $offset = $updateId + 1;
            if (@file_put_contents($offsetFile, (string)$offset) === false) {
                poller_log('err', 'cannot persist offset file — update ' . $updateId . ' may redeliver (Faoxima dedupes by update_id)', $token);
            }
        } else {
            // Do not advance the offset: same update is retried next loop.
            // Faoxima dedupes by update_id, so a retry after a partial
            // processing is safe (same guarantee as Telegram webhook retries).
            poller_log('err', 'local delivery failed for update ' . $updateId . ' (http ' . $localCode . ') — will retry', $token);
            sleep(2);
            break;
        }
    }
}
