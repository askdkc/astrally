"""Build tiny random local pipelines for integration tests. No downloaded weights."""

import sys
from pathlib import Path

import torch
from diffusers import (
    AutoencoderKL,
    AutoencoderKLWan,
    FlowMatchEulerDiscreteScheduler,
    FluxPipeline,
    FluxTransformer2DModel,
    UniPCMultistepScheduler,
    WanPipeline,
    WanTransformer3DModel,
)
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import (
    CLIPTextConfig,
    CLIPTextModel,
    PreTrainedTokenizerFast,
    T5Config,
    T5EncoderModel,
    UMT5Config,
    UMT5EncoderModel,
)

root = Path(sys.argv[1])
torch.manual_seed(1)
raw = Tokenizer(
    models.WordLevel({"<pad>": 0, "<unk>": 1, "rain": 2, "cloud": 3}, unk_token="<unk>")
)
raw.pre_tokenizer = pre_tokenizers.Whitespace()
tokens = PreTrainedTokenizerFast(
    tokenizer_object=raw, unk_token="<unk>", pad_token="<pad>", model_max_length=32
)
text = dict(vocab_size=4, d_model=32, d_kv=8, d_ff=64, num_layers=1, num_heads=4)
attention = dict(num_attention_heads=2, attention_head_dim=16, num_layers=2)
WanPipeline(
    tokenizer=tokens,
    text_encoder=UMT5EncoderModel(UMT5Config(**text)),
    vae=AutoencoderKLWan(base_dim=4, dim_mult=[1, 2, 4, 4], num_res_blocks=1),
    transformer=WanTransformer3DModel(text_dim=32, freq_dim=16, ffn_dim=64, **attention),
    scheduler=UniPCMultistepScheduler(
        prediction_type="flow_prediction", use_flow_sigmas=True, flow_shift=3.0
    ),
).save_pretrained(root / "wan")
FluxPipeline(
    tokenizer=tokens,
    tokenizer_2=tokens,
    text_encoder=CLIPTextModel(
        CLIPTextConfig(
            bos_token_id=2,
            eos_token_id=3,
            vocab_size=4,
            hidden_size=32,
            intermediate_size=64,
            num_attention_heads=4,
            num_hidden_layers=1,
        )
    ),
    text_encoder_2=T5EncoderModel(T5Config(**text)),
    vae=AutoencoderKL(
        down_block_types=("DownEncoderBlock2D",) * 4,
        up_block_types=("UpDecoderBlock2D",) * 4,
        block_out_channels=(8, 8, 8, 8),
        norm_num_groups=4,
        shift_factor=0.1,
        latent_channels=16,
    ),
    transformer=FluxTransformer2DModel(
        num_single_layers=1,
        joint_attention_dim=32,
        pooled_projection_dim=32,
        guidance_embeds=True,
        axes_dims_rope=(4, 6, 6),
        **attention,
    ),
    scheduler=FlowMatchEulerDiscreteScheduler(),
).save_pretrained(root / "flux")
