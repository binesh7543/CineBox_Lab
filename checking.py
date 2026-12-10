# checking.py
import logging

log = logging.getLogger("checking")

def route_request(plan: dict) -> str:
    """
    यह फंक्शन तय करता है कि रेंडरिंग किस रास्ते से जाएगी।
    फिलहाल 100% ट्रैफिक Raw Pipeline (Direct Line) पर जाएगा।
    """
    meta = plan.get("meta", {})
    mode = meta.get("mode", "video") # 'image' या 'video'
    
    # भविष्य के लिए होल्ड किए गए रास्ते (Placeholders)
    if meta.get("use_world_library"):
        log.info("Routing to World Library (ON HOLD) - Falling back to Raw")
        # return "world_library" 
        
    if meta.get("use_video_effect"):
        log.info("Routing to Video Effects (ON HOLD) - Falling back to Raw")
        # return "video_effect"

    # वर्तमान सक्रिय रास्ता (Active Direct Line)
    if mode == "image":
        return "raw_image"
    
    return "raw_video"
