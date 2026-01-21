import sys
import struct
import asyncio
import platform
import threading
import time
import pygame
from bleak import BleakScanner, BleakClient

# --- Pygame Setup ---
pygame.init()
WIDTH, HEIGHT = 800, 600
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("ESP32 9-DOF Controller (5-Step Calibration)")
font = pygame.font.Font(None, 40)
font_instr = pygame.font.Font(None, 30)
font_debug = pygame.font.Font(None, 24)
clock = pygame.time.Clock()

# --- Colors ---
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
GRAY = (200, 200, 200)
GREEN = (0, 200, 0)
BLUE_PROJ = (50, 50, 255)

# --- Game State ---
player_pos = [WIDTH // 2, HEIGHT // 2]
player_size = 50
bullets = []
bullet_size = 15
bullet_speed = 10
last_shot_time = 0
shot_delay = 100

# --- Calibration State ---
# Stages:
# 0: Wait for Connect
# 1: Set Base (Center)
# 2: Set Left Limit
# 3: Set Right Limit
# 4: Set Up Limit
# 5: Set Down Limit
# 6: Game Active
calib_stage = 0

# Calibration Values (X = Acc X, Y = Acc Y)
calib_data = {
    "base_x": 0.0, "base_y": 0.0,
    "left_x": 0.0, "right_x": 0.0,
    "up_y": 0.0, "down_y": 0.0
}

# --- BLE Configuration ---
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
ALL_DATA_CHAR_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a9"
DATA_FORMAT = '<10f'
DATA_SIZE = struct.calcsize(DATA_FORMAT)

# --- SHARED DATA ---
g_sensor_data = {
    "pressure": 800.0,
    "acc": [0.0, 0.0, 0.0],
    "gyro": [0.0, 0.0, 0.0],
    "connected": False
}
g_data_lock = threading.Lock()


# --- Helper: Map Range ---
def map_range(value, in_min, in_max, out_min, out_max):
    """Maps a value from one range to another."""
    if (in_max - in_min) == 0: return out_min
    return out_min + (
                ((value - in_min) / (in_max - in_min)) * (out_max - out_min))


# --- Helper: Color Logic ---
def get_pressure_color(pressure_val):
    PRESS_NO_TOUCH = 700.0;
    PRESS_HARD_TOUCH = 50.0
    clamped = max(PRESS_HARD_TOUCH, min(pressure_val, PRESS_NO_TOUCH))
    norm = (clamped - PRESS_HARD_TOUCH) / (PRESS_NO_TOUCH - PRESS_HARD_TOUCH)
    r = int(255 * (1.0 - norm))
    b = int(255 * norm)
    g = int(100 * (1.0 - abs(norm - 0.5) * 2))
    return (r, g, b)


# --- BLE Notification ---
def notification_handler(sender, data: bytearray):
    global g_sensor_data
    if len(data) != DATA_SIZE: return
    try:
        unpacked = struct.unpack(DATA_FORMAT, data)
        with g_data_lock:
            g_sensor_data["pressure"] = unpacked[0]
            g_sensor_data["acc"] = unpacked[1:4]
            g_sensor_data["gyro"] = unpacked[4:7]
    except:
        pass


# --- BLE Task ---
async def ble_task():
    global g_sensor_data
    print("BLE: Scanning...")
    device = await BleakScanner.find_device_by_filter(
        lambda d, ad: SERVICE_UUID.lower() in [u.lower() for u in
                                               ad.service_uuids]
    )
    if not device: return

    while True:
        try:
            async with BleakClient(device) as client:
                if not client.is_connected: continue
                with g_data_lock:
                    g_sensor_data["connected"] = True
                await client.start_notify(ALL_DATA_CHAR_UUID,
                                          notification_handler)
                while client.is_connected: await asyncio.sleep(1)
            with g_data_lock:
                g_sensor_data["connected"] = False
        except:
            with g_data_lock:
                g_sensor_data["connected"] = False
            await asyncio.sleep(5)


def start_ble_loop():
    if platform.system() == "Windows":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(ble_task())


# --- Draw Text Helper ---
def draw_centered(text, y_off, color=BLACK):
    t_obj = font.render(text, True, color)
    rect = t_obj.get_rect(center=(WIDTH // 2, HEIGHT // 2 + y_off))
    screen.blit(t_obj, rect)


# --- MAIN LOOP ---
def main():
    global player_pos, bullets, last_shot_time, calib_stage, calib_data

    running = True
    while running:
        # 1. Events
        for event in pygame.event.get():
            if event.type == pygame.QUIT: running = False

            # SPACEBAR to Advance Calibration
            if event.type == pygame.KEYDOWN and event.key == pygame.K_SPACE:
                with g_data_lock:
                    local = g_sensor_data.copy()

                if calib_stage == 1:  # Base
                    calib_data["base_x"] = local["acc"][0]
                    calib_data["base_y"] = local["acc"][1]
                    calib_stage += 1
                elif calib_stage == 2:  # Left
                    calib_data["left_x"] = local["acc"][0]
                    calib_stage += 1
                elif calib_stage == 3:  # Right
                    calib_data["right_x"] = local["acc"][0]
                    calib_stage += 1
                elif calib_stage == 4:  # Up
                    calib_data["up_y"] = local["acc"][1]
                    calib_stage += 1
                elif calib_stage == 5:  # Down
                    calib_data["down_y"] = local["acc"][1]
                    calib_stage += 1  # -> 6 (Game Active)
                elif calib_stage == 6:
                    # Reset calibration if pressed during game
                    calib_stage = 1

                    # 2. Get Data
        with g_data_lock:
            local = g_sensor_data.copy()
        curr_acc_x = local["acc"][0]
        curr_acc_y = local["acc"][1]

        # 3. Logic & Drawing
        screen.fill(WHITE)

        # CHECK CONNECTION FIRST
        if not local["connected"]:
            calib_stage = 0  # Force wait
            draw_centered("Waiting for BLE Connection...", 0, (255, 0, 0))

        elif calib_stage == 0 and local["connected"]:
            calib_stage = 1  # Auto start calib once connected

        # --- CALIBRATION WIZARD ---
        elif calib_stage == 1:
            draw_centered("CALIBRATION 1/5", -100, GRAY)
            draw_centered("Hold Controller in CENTER (Neutral)", -40)
            draw_centered(f"X: {curr_acc_x:.2f}  Y: {curr_acc_y:.2f}", 20,
                          BLUE_PROJ)
            draw_centered("Press [SPACE] to Confirm Base", 80, GREEN)

        elif calib_stage == 2:
            draw_centered("CALIBRATION 2/5", -100, GRAY)
            draw_centered("Tilt LEFT (Max Range)", -40)
            draw_centered(f"Curr X: {curr_acc_x:.2f}", 20, BLUE_PROJ)
            draw_centered("Press [SPACE] to Confirm Left", 80, GREEN)

        elif calib_stage == 3:
            draw_centered("CALIBRATION 3/5", -100, GRAY)
            draw_centered("Tilt RIGHT (Max Range)", -40)
            draw_centered(f"Curr X: {curr_acc_x:.2f}", 20, BLUE_PROJ)
            draw_centered("Press [SPACE] to Confirm Right", 80, GREEN)

        elif calib_stage == 4:
            draw_centered("CALIBRATION 4/5", -100, GRAY)
            draw_centered("Tilt UP (Max Range)", -40)
            draw_centered(f"Curr Y: {curr_acc_y:.2f}", 20, BLUE_PROJ)
            draw_centered("Press [SPACE] to Confirm Up", 80, GREEN)

        elif calib_stage == 5:
            draw_centered("CALIBRATION 5/5", -100, GRAY)
            draw_centered("Tilt DOWN (Max Range)", -40)
            draw_centered(f"Curr Y: {curr_acc_y:.2f}", 20, BLUE_PROJ)
            draw_centered("Press [SPACE] to Confirm Down", 80, GREEN)

        # --- GAME ACTIVE ---
        elif calib_stage == 6:
            # Color
            p_color = get_pressure_color(local["pressure"])

            # Shooting
            now = pygame.time.get_ticks()
            if local["pressure"] < 200 and (now - last_shot_time > shot_delay):
                bullets.append([player_pos[0] + 25 - 7, player_pos[1]])
                last_shot_time = now

            # MOVEMENT MAPPING
            # We map current Acc X from [Left_Val, Right_Val] -> Screen [0, WIDTH]
            # We map current Acc Y from [Up_Val, Down_Val] -> Screen [0, HEIGHT]

            # 1. X Axis
            mapped_x = map_range(curr_acc_x, calib_data["left_x"],
                                 calib_data["right_x"], 0, WIDTH - player_size)
            # 2. Y Axis
            mapped_y = map_range(curr_acc_y, calib_data["up_y"],
                                 calib_data["down_y"], 0, HEIGHT - player_size)

            # Smooth update (Linear Interpolation for less jitter)
            player_pos[0] += (mapped_x - player_pos[0]) * 0.2
            player_pos[1] += (mapped_y - player_pos[1]) * 0.2

            # # Direct mapping (more responsive, clamp to screen)
            # player_pos[0] = max(0, min(mapped_x, WIDTH - player_size))
            # player_pos[1] = max(0, min(mapped_y, HEIGHT - player_size))

            # Bullets
            bullets[:] = [b for b in bullets if b[1] > -15]
            for b in bullets: b[1] -= bullet_speed

            # Draw Game
            pygame.draw.rect(screen, p_color,
                             (*player_pos, player_size, player_size))
            for b in bullets: pygame.draw.rect(screen, BLUE_PROJ, (*b, 15, 15))

            # HUD
            t = font_debug.render("Press SPACE to Recalibrate", True, GRAY)
            screen.blit(t, (10, HEIGHT - 30))

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()
    sys.exit()


if __name__ == "__main__":
    t = threading.Thread(target=start_ble_loop, daemon=True)
    t.start()
    main()