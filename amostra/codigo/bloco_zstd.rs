//! Roteador de Atenção — POC em Rust (produção)
pub fn route(data: &[u8], kind: Kind) -> Bloco {
    match kind {
        Kind::Imagem => fovea::compressao_seletiva(data),
        Kind::Texto => Bloco::zstd(data, 3),
        Kind::Av => Bloco::store(data), // Silero VAD entra aqui
    }
}
