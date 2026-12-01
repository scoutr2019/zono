<?php
// Anonymous usage statistics: once a day an installed Zono says "I'm here" with a random number (not linked to a
// person), its version, language and Windows version, and how it is doing: counts and times only (starts, crashes,
// hangs, start time, kinds of errors). Nothing about what is watched, no provider, no IP address.
require __DIR__ . '/lib.php';
$data = read_json(8192);
$id = (string)($data['id'] ?? '');
if (!preg_match('/^[0-9a-f]{32}$/', $id)) answer(400, ['error' => 'bad id']);
$version = text($data, 'version', 20, '/^[0-9.]*$/');
$language = text($data, 'language', 5, '/^[a-z]*$/');
$windows = text($data, 'windows', 40);
$day = gmdate('Y-m-d');
$pdo = db();
// (works with old SQLite versions too: no "ON CONFLICT … DO UPDATE")
$pdo->prepare('INSERT OR IGNORE INTO installs (id, first_day, last_day, version, language, windows) VALUES (?, ?, ?, ?, ?, ?)')
    ->execute([$id, $day, $day, $version, $language, $windows]);
$pdo->prepare('UPDATE installs SET last_day = ?, version = ?, language = ?, windows = ? WHERE id = ?')
    ->execute([$day, $version, $language, $windows, $id]);
$pdo->prepare('INSERT OR IGNORE INTO activity (day, id, version) VALUES (?, ?, ?)')->execute([$day, $id, $version]);
$health = $data['health'] ?? null;
if (is_array($health)) {
    $number = function (string $key) use ($health): int { return max(0, min(1000000, (int)($health[$key] ?? 0))); };
    // only short names and numbers: "KeyError app.py:draw_hero" => 3, "home" => 2
    $table = function (string $key) use ($health): string {
        $clean = [];
        foreach ((is_array($health[$key] ?? null) ? $health[$key] : []) as $name => $n) {
            $name = cut((string)$name, 80);
            if (count($clean) < 12 && preg_match('/^[A-Za-z0-9_ .:\-?+<>]*$/', $name)) $clean[$name] = max(0, min(1000000, (int)$n));
        }
        return json_encode($clean);
    };
    $pdo->prepare('INSERT OR REPLACE INTO health (day, id, version, starts, unclean, crashes, freezes, stalls, worst_stall_ms,
                   errors, start_ms, refresh_ms, library, stall_pages, error_kinds, update_state)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)')
        ->execute([$day, $id, $version, $number('starts'), $number('unclean'), $number('crashes'), $number('freezes'),
                   $number('stalls'), $number('worst_stall_ms'), $number('errors'), $number('start_ms'), $number('refresh_ms'),
                   text($health, 'library', 10, '/^[0-9k<+\-]*$/'), $table('stall_pages'), $table('error_kinds'),
                   text($health, 'update', 40, '/^[A-Za-z ]*$/')]);
}
answer(200, ['ok' => true]);
