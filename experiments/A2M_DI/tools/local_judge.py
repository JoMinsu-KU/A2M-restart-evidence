"""Third family for the E5 judge, isolated from the actor model map."""
import argparse
from local_models import MODELS,install_model
from serve_local import launch
from provider import ROUTES,smoke
MODEL=("bartowski/microsoft_Phi-4-mini-instruct-GGUF","7ff82c2aaa4dde30121698a973765f39be5288c0",
       "microsoft_Phi-4-mini-instruct-Q4_K_M.gguf","01999f17c39cc3074afae5e9c539bc82d45f2dd7faa3917c66cbef76fce8c0c2")
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("mode",choices=["install","serve","smoke"]);a=p.parse_args()
    MODELS["phi"]=MODEL;ROUTES["J2"]=("phi",18323)
    if a.mode=="install":install_model(MODEL)
    elif a.mode=="serve":launch("phi",2,18323)
    else:smoke("J2")
