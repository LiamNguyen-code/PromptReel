"""Script dòng lệnh (Bước 1 trong plan).

Ví dụ:
  python cli.py video.mp4 --target veo
  python cli.py video.mp4 --target grok --platform tiktok --english --scenes
  python cli.py "https://www.tiktok.com/@user/video/123" --platform tiktok
  python cli.py --from-json samples/sample_analysis.json --target claude   (không gọi API)
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

from promptreel import analyzer, config, downloader, history, prompt_builder, video

sys.stdout.reconfigure(encoding="utf-8")

NOTICE = ("Lưu ý: không thể khôi phục đúng prompt gốc. Tool chỉ mô tả lại video "
          "thật chi tiết rồi viết thành prompt (reverse prompting).")


def main() -> int:
    ap = argparse.ArgumentParser(description="Video AI -> Prompt tiếng Việt")
    ap.add_argument("video", nargs="?", help="file video (mp4/mov/webm) hoặc link TikTok/Facebook")
    ap.add_argument("--max-duration", type=int, choices=config.DURATION_CHOICES,
                    default=int(config.MAX_DURATION_SEC), help="độ dài video tối đa (giây), mặc định %(default)s")
    ap.add_argument("--target", choices=list(config.TARGETS), default="veo")
    ap.add_argument("--platform", choices=list(config.PLATFORMS), default="none")
    ap.add_argument("--scenes", action="store_true", help="tách cảnh bằng PySceneDetect")
    ap.add_argument("--english", action="store_true", help="xuất thêm bản tiếng Anh (thêm 1 lần gọi API)")
    ap.add_argument("--from-json", help="dùng file JSON phân tích có sẵn, không gọi API")
    ap.add_argument("--save-json", help="lưu JSON phân tích ra file")
    ap.add_argument("--no-history", action="store_true")
    ap.add_argument("--usage", action="store_true", help="xem số token/chi phí ước tính đã dùng (tất cả key)")
    ap.add_argument("--api-key", help="Gemini API key (mặc định lấy GEMINI_API_KEY trong .env)")
    ap.add_argument("--save", choices=["mp4", "mp3"],
                    help="chỉ tải video MP4 / MP3 từ link về thư mục --out, không phân tích (không tốn token)")
    ap.add_argument("--out", default="downloads", help="thư mục lưu file khi dùng --save (mặc định: downloads)")
    args = ap.parse_args()

    if args.save:
        if not args.video or not downloader.is_url(args.video):
            ap.error("--save cần một link TikTok/Facebook")
        try:
            path, tmp = downloader.save_media(args.video, args.save,
                                              progress=lambda m: print(f"[..] {m}", file=sys.stderr))
        except video.VideoError as e:
            print(f"[Lỗi] {e}", file=sys.stderr)
            return 1
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / Path(path).name
        shutil.move(path, dest)
        downloader.cleanup(tmp)
        print(f"Đã lưu: {dest.resolve()} ({dest.stat().st_size / 1024 / 1024:.1f} MB)")
        return 0
    key = (args.api_key or config.GEMINI_API_KEY or "").strip()
    kid = history.key_id(key)

    if args.usage:
        s = history.usage_summary()
        for k, lb in [("today", "Hôm nay"), ("all_time", "Tổng")]:
            d = s[k]
            print(f"{lb}: {d['calls']} lượt, {d['input_tokens']:,} token vào, "
                  f"{d['output_tokens']:,} token ra, ≈ {d['cost_usd']:.4f} USD")
        print(f"Giới hạn: {config.DAILY_CALL_LIMIT or 'không'} lượt/ngày, "
              f"{config.DAILY_BUDGET_USD or 'không'} USD/ngày, {config.MAX_OUTPUT_TOKENS} token ra/lượt")
        return 0

    info = None
    calls = []
    tmp = None
    log = lambda m: print(f"[..] {m}", file=sys.stderr)
    try:
        src = args.video
        if src and downloader.is_url(src):
            src, tmp = downloader.download(src, progress=log, max_duration=args.max_duration)
        if args.from_json:
            analysis = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
            if src:
                info = video.validate(src, args.max_duration)
        else:
            if not src:
                ap.error("cần đường dẫn video, link TikTok/Facebook hoặc --from-json")
            info = video.validate(src, args.max_duration)
            print(f"[i] {info.duration}s, {info.width}x{info.height} ({info.aspect_ratio}), {info.fps} fps",
                  file=sys.stderr)
            scenes = video.detect_scenes(info.path) if args.scenes else []
            if scenes:
                print(f"[i] Phát hiện {len(scenes)} cảnh", file=sys.stderr)
            analysis = analyzer.analyze(info, scenes, args.platform, progress=log, usage_out=calls,
                                        api_key=key)
    except (video.VideoError, analyzer.AnalyzerError) as e:
        print(f"[Lỗi] {e}", file=sys.stderr)
        if calls:
            print(f"[$] {analyzer.usage_text(calls, kid)}", file=sys.stderr)
        return 1
    finally:
        downloader.cleanup(tmp)

    if args.save_json:
        Path(args.save_json).write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")

    result = prompt_builder.build(analysis, args.target, args.platform, info.to_dict() if info else None)
    prompt_en = ""
    if args.english:
        try:
            prompt_en = analyzer.translate_to_english(result["prompt"], usage_out=calls, api_key=key)
        except analyzer.AnalyzerError as e:
            print(f"[Lỗi] {e}", file=sys.stderr)

    print(NOTICE + "\n")
    print(f"===== PROMPT ({config.TARGETS[args.target]['label']}) =====")
    print(result["prompt"])
    if result["negative_prompt"]:
        print("\n===== NEGATIVE PROMPT =====\n" + result["negative_prompt"])
    if prompt_en:
        print("\n===== ENGLISH =====\n" + prompt_en)
    if result["social"]:
        print("\n===== GỢI Ý ĐĂNG BÀI =====\n" + prompt_builder.social_text(result["social"]))

    if calls:
        print(f"\n[$] {analyzer.usage_text(calls, kid)}")
    if not args.no_history and not args.from_json:
        name = args.video if downloader.is_url(args.video) else Path(args.video).name
        history.save(name, args.target, args.platform, analysis, result["prompt"], prompt_en, kid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
