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
pygame.display.set_caption("ESP32 S3 BLE Game (9-DOF + TakkTile)")
font = pygame.font.Font(None, 36)
f_sml = pygame.font.Font(None, 24)
clock = pygame.time.Clock()

# --- Colors ---
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
BLUE_PROJ = (50, 50, 255)

# --- Game State ---
player_pos = [WIDTH // 2, HEIGHT // 2]
player_size = 50
bullets = []
bullet_size = 15
bullet_speed = 10
last_shot_time = 0
shot_delay = 100

# --- BLE Configuration ---
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
ALL_DATA_CHAR_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a9"
DATA_FORMAT = '<10f'  # 1 Pressure + 9 IMU floats
DATA_SIZE = struct.calcsize(DATA_FORMAT)

# --- SHARED DATA STATE ---
g_sensor_data = {
    "pressure": 800.0,
    "acc": [0.0, 0.0, 0.0],
    "gyro": [0.0, 0.0, 0.0],
    "mag": [0.0, 0.0, 0.0],
    "connected": False
}
g_data_lock = threading.Lock()


# ==========================================
# Color Mapping Function
# ==========================================
def get_pressure_color(pressure_val):
    """Maps pressure to Blue (light) -> Red (hard)."""
    PRESS_NO_TOUCH = 700.0
    PRESS_HARD_TOUCH = 50.0

    clamped_val = max(PRESS_HARD_TOUCH, min(pressure_val, PRESS_NO_TOUCH))
    range_span = PRESS_NO_TOUCH - PRESS_HARD_TOUCH
    if range_span == 0: range_span = 1
    normalized = (clamped_val - PRESS_HARD_TOUCH) / range_span

    r = int(255 * (1.0 - normalized))
    b = int(255 * normalized)
    g = int(100 * (1.0 - abs(normalized - 0.5) * 2))

    return (r, g, b)


# --- BLE Handlers ---
def notification_handler(sender, data: bytearray):
    global g_sensor_data, g_data_lock
    if len(data) != DATA_SIZE: return
    try:
        unpacked = struct.unpack(DATA_FORMAT, data)
        with g_data_lock:
            g_sensor_data["pressure"] = unpacked[0]
            g_sensor_data["acc"] = unpacked[1:4]
            g_sensor_data["gyro"] = unpacked[4:7]
            g_sensor_data["mag"] = unpacked[7:10]
    except Exception as e:
        print(f"Unpack Error: {e}")


async def ble_task():
    global g_sensor_data, g_data_lock
    print("BLE Thread: Scanning...")
    device = await BleakScanner.find_device_by_filter(
        lambda d, ad: SERVICE_UUID.lower() in [u.lower() for u in
                                               ad.service_uuids]
    )
    if device is None:
        print("BLE Thread: Device not found.")
        return
    print(f"BLE Thread: Found {device.name}")

    while True:
        try:
            async with BleakClient(device) as client:
                if not client.is_connected: continue
                print("BLE Thread: Connected.")
                with g_data_lock:
                    g_sensor_data["connected"] = True
                await client.start_notify(ALL_DATA_CHAR_UUID,
                                          notification_handler)
                while client.is_connected: await asyncio.sleep(1)
            print("BLE Thread: Disconnected.")
            with g_data_lock:
                g_sensor_data["connected"] = False
        except Exception as e:
            print(f"BLE Error: {e}")
            with g_data_lock:
                g_sensor_data["connected"] = False
            await asyncio.sleep(5)


def start_ble_loop():
    if platform.system() == "Windows":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(ble_task())


# --- Helper ---
def draw_text(text, font, color, surface, x, y):
    text_obj = font.render(text, True, color)
    surface.blit(text_obj, (x, y))


# --- MAIN GAME LOOP ---
def main():
    global player_pos, bullets, last_shot_time, g_sensor_data, g_data_lock

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
                break

        # Get Data
        with g_data_lock:
            local = g_sensor_data.copy()

        curr_press = local["pressure"]
        time_now = pygame.time.get_ticks()

        # Update Color
        player_color = get_pressure_color(curr_press)

        # Game Logic
        if curr_press < 200 and (time_now - last_shot_time > shot_delay):
            bullets.append([player_pos[0] + player_size // 2 - bullet_size // 2,
                            player_pos[1]])
            last_shot_time = time_now

        # Move (Acc X, Gyro Z)
        move_x = (local["acc"][0] * 4.0) - (local["gyro"][2] * 2.0)
        move_y = -(local["acc"][1] * 4.0)
        player_pos[0] = max(0, min(player_pos[0] + move_x, WIDTH - player_size))
        player_pos[1] = max(0,
                            min(player_pos[1] + move_y, HEIGHT - player_size))

        bullets[:] = [b for b in bullets if b[1] > -bullet_size]
        for bullet in bullets: bullet[1] -= bullet_speed

        # Draw
        screen.fill(WHITE)
        pygame.draw.rect(screen, player_color,
                         (*player_pos, player_size, player_size))
        for bullet in bullets:
            pygame.draw.rect(screen, BLUE_PROJ,
                             (*bullet, bullet_size, bullet_size))

        # --- DEBUG TEXT (All 9-DOF) ---
        # 1. Pressure
        draw_text(f"Pressure: {curr_press:.0f}", f_sml, BLACK, screen, 10, 10)

        # 2. Accelerometer (X, Y, Z)
        acc_str = f"Acc:  {local['acc'][0]:.2f}, {local['acc'][1]:.2f}, {local['acc'][2]:.2f}"
        draw_text(acc_str, f_sml, BLACK, screen, 10, 35)

        # 3. Gyroscope (X, Y, Z)
        gyro_str = f"Gyro: {local['gyro'][0]:.2f}, {local['gyro'][1]:.2f}, {local['gyro'][2]:.2f}"
        draw_text(gyro_str, f_sml, BLACK, screen, 10, 60)

        # 4. Magnetometer (X, Y, Z)
        mag_str = f"Mag:  {local['mag'][0]:.2f}, {local['mag'][1]:.2f}, {local['mag'][2]:.2f}"
        draw_text(mag_str, f_sml, BLACK, screen, 10, 85)

        # 5. Connection Status
        if local["connected"]:
            draw_text("Connected", f_sml, (0, 150, 0), screen, 10, 115)
        else:
            draw_text("Scanning...", f_sml, (255, 0, 0), screen, 10, 115)

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()
    sys.exit()


if __name__ == "__main__":
    t = threading.Thread(target=start_ble_loop, daemon=True)
    t.start()
    main()