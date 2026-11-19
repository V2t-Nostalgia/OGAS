// Exercise the real registry and interception functions with synthetic objects.
// This is not game acceptance; ELF qualification and Headless runs are separate.
#include "../actor_control.cpp"
#include <iostream>
#include <stdexcept>

namespace iag::native_runtime {
bool admitted = true;
bool MultiplayerAdmissionOpen() noexcept { return admitted; }
bool MultiplayerWriteAllowed(const GameApi&) noexcept { return admitted; }
const char* MultiplayerGuardReason() noexcept { return "multiplayer_locked"; }
bool GuardedPostCommand(const GameApi&,void*) noexcept { return false; }
const RecoveredSdk& ActiveRecoveredSdk() noexcept { static RecoveredSdk sdk{}; return sdk; }
}
using namespace iag::native_runtime;
namespace {
int checks=0, updates=0, flushed=0, constructed=0, loaded=0;
template<class T> void Put(void* p,std::size_t offset,T value) {
  std::memcpy(static_cast<unsigned char*>(p)+offset,&value,sizeof(value));
}
void Require(bool value) { ++checks; if(!value) throw std::runtime_error("actor control assertion " + std::to_string(checks)); }
bool OriginalUpdate(void*) { ++updates; return false; }
void OriginalFlush(void* ai) {
  std::int32_t count=0; Read(ai,0x52cU,count); flushed+=count;
  Put(ai,0x52cU,std::int32_t{0});
}
void OriginalConstruct(void*) { ++constructed; }
void OriginalLoad(void*,void*) { ++loaded; }
}
int main() {
  alignas(void*) std::array<unsigned char,4096> memory{},world{},database{},entries{};
  alignas(void*) std::array<unsigned char,8192> country{},other{};
  alignas(void*) std::array<unsigned char,1536> ai{},other_ai{};
  BuildProfile build{};
  build.core.current_game_state=0x100;
  build.core.country_id_offset=0x20;
  GameApi game(reinterpret_cast<std::uintptr_t>(memory.data()),build);
  Profile profile{"fixture",0x900,{{{0x400,{},14},{0x500,{},14},{0x600,{},14},{0x700,{},14}}}};
  auto& s=Get(); s.game=&game; s.profile=&profile; s.countries={0x108,0x110,0x20};
  s.installed=true; s.generation=1; s.start_ticks=StartTicks();
  s.original={reinterpret_cast<void*>(&OriginalUpdate),reinterpret_cast<void*>(&OriginalFlush),
              reinterpret_cast<void*>(&OriginalConstruct),reinterpret_cast<void*>(&OriginalLoad)};
  Put(memory.data(),0x100,world.data()); Put(memory.data(),0x108,database.data());
  Put(database.data(),0x18,entries.data()); Put(database.data(),0x20,std::uint32_t{3});
  Put(entries.data(),24,country.data()); Put(entries.data(),40,other.data());
  const std::uint32_t ref=0x01000001, other_ref=0x02000002;
  Put(country.data(),0x20,ref); Put(other.data(),0x20,other_ref);
  Put(country.data(),0x1ad8,ai.data()); Put(other.data(),0x1ad8,other_ai.data());
  Put(ai.data(),0,game.Address(profile.ai_vtable)); Put(other_ai.data(),0,game.Address(profile.ai_vtable));
  Put(ai.data(),0x3a0,ref); Put(other_ai.data(),0x3a0,other_ref);
  const auto w=reinterpret_cast<std::uintptr_t>(world.data()); std::string error;
  Require(!ActorControlAllowsSubmission(game,ref,w,42,error));
  Put(ai.data(),0x52c,std::int32_t{2});
  Require(!ClaimActorControl(game,country.data(),ref,w,42,error));
  Require(!Update(ai.data()) && updates==1);
  Flush(ai.data()); Require(flushed==2);
  Require(ClaimActorControl(game,country.data(),ref,w,42,error));
  Require(ActorControlAllowsSubmission(game,ref,w,42,error));
  Require(Update(ai.data()) && updates==1);
  Require(!Update(other_ai.data()) && updates==2);
  Require(!ActorControlAllowsSubmission(game,ref,w,43,error));
  Require(!ClaimActorControl(game,country.data(),1,w,42,error));
  Put(ai.data(),0x52c,std::int32_t{3});
  Flush(ai.data()); Require(flushed==2);
  std::int32_t pending=0; Read(ai.data(),0x52c,pending); Require(pending==3);
  Require(!ActorControlAllowsSubmission(game,ref,w,42,error));
  admitted=false;
  Require(!ActorControlAllowsSubmission(game,ref,w,42,error));
  Require(!Update(ai.data()) && updates==3);
  Flush(ai.data()); Require(flushed==5);
  Require(!ReleaseActorControl(game,ref,w,42,error));
  admitted=true;
  Require(ReleaseActorControl(game,ref,w,42,error));
  Require(!Update(ai.data()) && updates==4);
  Require(ClaimActorControl(game,country.data(),ref,w,42,error));
  Put(country.data(),0x20,std::uint32_t{0x02000001});
  Require(!Update(ai.data()) && updates==5);
  Require(!ActorControlAllowsSubmission(game,ref,w,42,error));
  Put(country.data(),0x20,ref);
  Construct(world.data()); Require(constructed==1 && s.actors.empty() && s.generation==2);
  Require(!Update(ai.data()) && updates==6);
  Require(ClaimActorControl(game,country.data(),ref,w,42,error));
  Load(world.data(),nullptr); Require(loaded==1 && s.actors.empty() && s.generation==3);
  Require(!ActorControlAllowsSubmission(game,ref,w,42,error));
  Require(ClaimActorControl(game,other.data(),other_ref,w,42,error));
  Require(!Update(ai.data()) && Update(other_ai.data()));
  s.installed=false;
  Require(!Update(other_ai.data()));
  std::cout<<checks<<" actor control checks passed\n";
}
