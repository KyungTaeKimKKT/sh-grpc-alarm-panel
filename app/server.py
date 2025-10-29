import grpc
from concurrent import futures
import cv2, base64, json, numpy as np
from grpc_dir import led_pb2, led_pb2_grpc
from led_analyzer import LED_Analyzer  # 기존 클래스
import asyncio
import os
from env_manager import get_env

# health
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_health.v1 import health as health_srv

DEFAULT_MAP_LED =  {
            "RED": {"color_bgr": (0,0,255), "threshold": 50.0},
            "GREEN": {"color_bgr": (0,255,0), "threshold": 50.0},
            "BLUE": {"color_bgr": (255,0,0), "threshold": 50.0},
            "YELLOW": {"color_bgr": (0,255,255), "threshold": 50.0},
            # "PURPLE": {"color_bgr": (255,0,255), "threshold": 50.0},
            # "CYAN": {"color_bgr": (255,255,0), "threshold": 50.0},
            # "WHITE": {"color_bgr": (255,255,255), "threshold": 50.0},
        }
GRPC_PORT = int(get_env("GRPC_PORT"))
MAX_WORKERS = int(get_env("MAX_WORKERS"))
DEFAULT_THRESHOLD = float(get_env("DEFAULT_THRESHOLD"))

print("================================================")
print(f"Environment Variables:")
print(f"GRPC_PORT: {GRPC_PORT}")
print(f"MAX_WORKERS: {MAX_WORKERS}")
print(f"DEFAULT_THRESHOLD: {DEFAULT_THRESHOLD}")
print("================================================")

def check_env():
    if not GRPC_PORT:
        raise ValueError("GRPC_PORT is not set")
    if not MAX_WORKERS:
        raise ValueError("MAX_WORKERS is not set")
    if not DEFAULT_THRESHOLD:
        raise ValueError("DEFAULT_THRESHOLD is not set")


def convert_numpy_bool(obj):
    if isinstance(obj, dict):
        return {k: convert_numpy_bool(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [convert_numpy_bool(v) for v in obj]
    elif isinstance(obj, np.bool_):
        return bool(obj)
    else:
        return obj

class LEDAnalyzerServicer(led_pb2_grpc.LEDAnalyzerServiceServicer):
    def Run(self, request, context):

        # 1. 이미지 로딩
        if request.source == "path":
            frame = cv2.imread(request.path)
            if frame is None:
                context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
                context.set_details("Invalid image path")
                return led_pb2.RunResponse()
        elif request.source == "image":
            nparr = np.frombuffer(request.image_bytes, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        else:
            context.set_code(grpc.StatusCode.INVALID_ARGUMENT)
            context.set_details("source must be 'image' or 'path'")
            return led_pb2.RunResponse()

        # 2. ROI, map_led 복원
        all_roi_dict = json.loads(request.all_roi_dict) if request.all_roi_dict else {}
        map_led = json.loads(request.map_led) if request.map_led else DEFAULT_MAP_LED
        threshold = float(request.threshold) if request.threshold else DEFAULT_THRESHOLD

        # 3. 분석 실행 (10-29변경 : 기존 grpc에서 image까지 받는것을 분석만 받고, 이미지는 의뢰한데서 처리함.)
        final_results = LED_Analyzer(threshold=threshold).run(
            image=frame,
            all_roi_dict=all_roi_dict,
            map_led=map_led
        )

        # 4. 결과 직렬화
        return led_pb2.RunResponse(
            final_results=json.dumps(convert_numpy_bool(final_results)),
            # final_image=self.image_post_process(final_image)
        )
    
    def image_post_process(self, image: np.ndarray) -> bytes:
        """ 1. fhd 급 resize
            2. jpeg 인코딩
        """
        resized = cv2.resize(image, (1920, 1080))
        ok, buffer = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        image_bytes = buffer.tobytes() if ok else b""
        return image_bytes


async def serve():
    # non-async health server implementation provided by grpcio-health-checking
    health_manager = health_srv.HealthServicer()
    server = grpc.aio.server(
        futures.ThreadPoolExecutor(max_workers=MAX_WORKERS),
        options=[
            ('grpc.max_send_message_length', 50 * 1024 * 1024),   # 50MB
            ('grpc.max_receive_message_length', 50 * 1024 * 1024),
        ]
    )
    led_pb2_grpc.add_LEDAnalyzerServiceServicer_to_server(LEDAnalyzerServicer(), server)
    health_pb2_grpc.add_HealthServicer_to_server(health_manager, server)

    # set overall serving status to NOT_SERVING until ready
    health_manager.set('', health_pb2.HealthCheckResponse.NOT_SERVING)
    
    server.add_insecure_port(f"[::]:{GRPC_PORT}")
    await server.start()
    # once server started, mark as SERVING
    health_manager.set('', health_pb2.HealthCheckResponse.SERVING)
    print(f"LED Analyzer gRPC Server started at port {GRPC_PORT}")
    try:
        await server.wait_for_termination()
    finally:
        # on shutdown mark NOT_SERVING
        health_manager.set('', health_pb2.HealthCheckResponse.NOT_SERVING)
        await server.stop(5)


if __name__ == "__main__":
    asyncio.run(serve())