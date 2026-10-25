#pragma once

#include <array>
#include <algorithm>
#include <bit>
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace iag::native_runtime {
inline constexpr char kCommandMemberScope[] = "command_token_and_complete_0x41_block.v1";

inline std::string BodyDigestSha256(std::span<const unsigned char> bytes) {
  constexpr std::array<std::uint32_t,64> k{
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
  std::array<std::uint32_t,8> h{0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
  std::vector<unsigned char> data(bytes.begin(),bytes.end());
  data.push_back(0x80);
  while(data.size()%64U != 56U) data.push_back(0);
  const auto bits=static_cast<std::uint64_t>(bytes.size())*8U;
  for(int i=7;i>=0;--i) data.push_back(static_cast<unsigned char>(bits>>(i*8)));
  for(std::size_t start=0;start<data.size();start+=64U) {
    std::array<std::uint32_t,64> w{};
    for(std::size_t i=0;i<16;++i) for(std::size_t j=0;j<4;++j) w[i]=(w[i]<<8U)|data[start+i*4U+j];
    for(std::size_t i=16;i<64;++i) {
      const auto s0=std::rotr(w[i-15],7)^std::rotr(w[i-15],18)^(w[i-15]>>3U);
      const auto s1=std::rotr(w[i-2],17)^std::rotr(w[i-2],19)^(w[i-2]>>10U);
      w[i]=w[i-16]+s0+w[i-7]+s1;
    }
    auto [a,b,c,d,e,f,g,v]=h;
    for(std::size_t i=0;i<64;++i) {
      const auto s1=std::rotr(e,6)^std::rotr(e,11)^std::rotr(e,25);
      const auto t1=v+s1+((e&f)^((~e)&g))+k[i]+w[i];
      const auto s0=std::rotr(a,2)^std::rotr(a,13)^std::rotr(a,22);
      const auto t2=s0+((a&b)^(a&c)^(b&c));
      v=g;g=f;f=e;e=d+t1;d=c;c=b;b=a;a=t1+t2;
    }
    h[0]+=a;h[1]+=b;h[2]+=c;h[3]+=d;h[4]+=e;h[5]+=f;h[6]+=g;h[7]+=v;
  }
  constexpr char hex[]="0123456789abcdef";
  std::string digest;
  for(auto word:h) for(int i=3;i>=0;--i) {
    const auto byte=static_cast<unsigned char>(word>>(i*8));
    digest += hex[byte>>4];digest += hex[byte&15];
  }
  return digest;
}

// Exact CBinLexer::GetTok 4.5.2 framing. This is not a Command schema or an
// encoder: unknown root blocks and incomplete/ambiguous framing fail closed.
struct CommandMemberScope {
  std::size_t member_begin=0,member_end=0,header_begin=0,header_end=0;
  std::vector<unsigned char> canonical;
};
struct CBinToken {std::uint16_t code;std::size_t begin,end;};
inline std::optional<std::vector<CBinToken>> LexCBinMembers(
    std::span<const unsigned char> body, std::size_t byte_budget = 8192U,
    std::size_t token_budget = 4096U) {
  if(body.size()<2U || body.size()>byte_budget) return std::nullopt;
  std::vector<CBinToken> tokens;
  tokens.reserve(std::min(body.size()/4U, token_budget));
  const auto word=[&](std::size_t at){return static_cast<std::uint16_t>(body[at]|(body[at+1U]<<8U));};
  for(std::size_t at=0;at<body.size();) {
    const auto begin=at;
    if(at+2U>body.size()) return std::nullopt;
    const auto code=word(at);at+=2U;
    if(code==0U) return std::nullopt;
    switch(code) {
      case 0x0c:case 0x0d:case 0x14:at+=4U;break;
      case 0x0e:at+=1U;break;
      case 0x167:case 0x29c:case 0x414:at+=8U;break;
      case 0x0f:case 0x17:
        if(at+2U>body.size()) return std::nullopt;
        at+=2U+word(at);break;
      default:break;
    }
    if(at>body.size()) return std::nullopt;
    tokens.push_back({code,begin,at});
    if(tokens.size()>token_budget) return std::nullopt;
  }
  return tokens;
}

using CBinPath = std::vector<std::uint16_t>;
struct CBinPathRange { CBinPath path; std::size_t begin, end; };
inline std::optional<std::vector<CBinPathRange>> SelectCBinPaths(
    std::span<const unsigned char> body, std::span<const CBinPath> paths) {
  const auto lexed = LexCBinMembers(body, 16U*1024U*1024U, 2U*1024U*1024U);
  if (!lexed) return std::nullopt;
  const auto& tokens = *lexed;
  std::vector<CBinPathRange> selected;
  CBinPath path;
  path.reserve(64U);
  std::size_t index = 0;
  const auto walk = [&](auto&& self, unsigned depth, bool scoped) -> bool {
    if (depth > 64U) return false;
    while (index < tokens.size()) {
      if (tokens[index].code == 4U) {
        if (!scoped) return false;
        ++index;
        return true;
      }
      const auto begin = index;
      const bool assignment = index+1U < tokens.size() && tokens[index+1U].code == 1U;
      const bool label = assignment && tokens[index].end-tokens[index].begin == 2U && tokens[index].code > 4U;
      if (assignment) {
        // Dynamic scalar keys do not become fabricated numeric token paths.
        if (tokens[index].code <= 4U) return false;
        if (label) path.push_back(tokens[index].code);
        index += 2U;
        if (index == tokens.size()) return false;
      }
      if (tokens[index].code == 3U) {
        ++index;
        if (!self(self, depth+1U, true)) return false;
      } else {
        if (tokens[index].code == 1U || tokens[index].code == 4U) return false;
        ++index;
      }
      if (label && std::find(paths.begin(), paths.end(), path) != paths.end())
        selected.push_back({path, tokens[begin].begin, tokens[index-1U].end});
      if (label) path.pop_back();
    }
    return !scoped;
  };
  if (!walk(walk, 0U, false)) return std::nullopt;
  std::sort(selected.begin(), selected.end(), [](const auto& a, const auto& b) { return a.begin < b.begin; });
  return selected;
}

inline std::optional<CommandMemberScope> CanonicalCommandMembers(std::span<const unsigned char> body) {
  const auto lexed = LexCBinMembers(body);
  if (!lexed) return std::nullopt;
  const auto& tokens = *lexed;
  if(tokens.size()<11U || tokens[1].code!=1U || tokens[2].code!=3U) return std::nullopt;
  CommandMemberScope result;
  std::size_t index=3U;
  while(index<tokens.size() && tokens[index].code!=4U) {
    const auto field=tokens[index].code;
    if((field!=0x1f3U && field!=0x41U) || index+2U>=tokens.size() ||
        tokens[index+1U].code!=1U || tokens[index+2U].code!=3U ||
        (field==0x1f3U?result.header_end:result.member_end)!=0U) return std::nullopt;
    const auto start=index;int depth=1;index+=3U;
    while(index<tokens.size() && depth) {
      depth+=(tokens[index].code==3U)-(tokens[index].code==4U);
      if(depth>64) return std::nullopt;
      ++index;
    }
    if(depth) return std::nullopt;
    if(field==0x41U) {result.member_begin=tokens[start].begin;result.member_end=tokens[index-1U].end;}
    else {result.header_begin=tokens[start].begin;result.header_end=tokens[index-1U].end;}
  }
  if(!result.member_end || !result.header_end || index!=tokens.size()-1U || tokens[index].code!=4U) return std::nullopt;
  result.canonical={body[0],body[1]};
  result.canonical.insert(result.canonical.end(),body.begin()+result.member_begin,body.begin()+result.member_end);
  return result;
}
}  // namespace iag::native_runtime
