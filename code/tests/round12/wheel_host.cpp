// Independent host-only ideal encoder/gyro fixture. No fitted-wheel evidence.
#include "StepperDrive.h"
#include "WheelPoseIntegrator.h"
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <cstdlib>
using desk_robot::WheelPoseIntegrator;
using desk_robot::StepperDrive;
static void check(bool ok) { if (!ok) throw std::runtime_error("host wheel contract"); }
static constexpr int nm_per_step=25051;  // rounded nominal pi*32.5/4075.7728 mm
static WheelPoseIntegrator::Calibration calibration() {
  WheelPoseIntegrator::Calibration c{};
  c.left_nm_per_count=c.right_nm_per_count=nm_per_step;
  c.left_forward_sign=1; c.right_forward_sign=-1; c.track_width_mm=100;
  c.max_pair_step_mm=25; c.max_pair_skew_ms=25; c.max_imu_skew_ms=50;
  c.max_age_ms=200; c.wheel_error_ppm=10000; c.imu_alignment_error_urad=1000;
  c.max_wheel_gyro_residual_urad=1000; c.max_xy_error_mm=30;
  c.max_yaw_error_urad=500000; c.stationary_gyro_step_urad=500;
  c.stationary_pairs_required=3; return c;
}
static WheelPoseIntegrator::Evidence sample(unsigned seq,unsigned ms,int l,int r,long yaw,long step) {
  WheelPoseIntegrator::Evidence e{};
  e.wheel.valid=true; e.wheel.pair_seq=seq; e.wheel.segment=1;
  e.wheel.left_delta=l; e.wheel.right_delta=-r; // mirror raw right sensor mounting
  e.wheel.left_ms=ms; e.wheel.right_ms=ms+10; e.wheel.skew_ms=10;
  e.wheel.left_seq=seq+10; e.wheel.right_seq=seq+20;
  e.imu_valid=true; e.imu_at_ms=ms+5; e.imu_segment=1;
  e.imu_yaw_urad=yaw; e.imu_step_urad=step; e.imu_error_urad=250;
  e.ground_traction_verified=true; // synthetic ground truth ONLY
  return e;
}
static int phase(unsigned mask) {
  const unsigned phases[]={1,3,2,6,4,12,8,9};
  for (int i=0;i<8;i++) if (mask==phases[i]) return i;
  throw std::runtime_error("invalid phase");
}
static int tick(StepperDrive& d,int& last,unsigned us,int percent) {
  const int current=phase(d.update(us,percent,true));
  const int delta=(current-last+8)%8;
  check(delta==0||delta==1||delta==7);
  last=current; d.record_commit(us);
  return delta==7 ? -1 : delta;
}
int main(int argc,char** argv) {
  check(argc==4||argc==5);
  const int L=std::atoi(argv[1]),R=std::atoi(argv[2]),duration=std::atoi(argv[3]);
  const bool bad=argc==5;
  WheelPoseIntegrator pose;
  check(pose.configure(calibration()));
  for(unsigned i=1;i<=3;i++) check(pose.observe(sample(i,100*i,0,0,0,0),100*i+10));
  check(pose.start_origin(310));
  StepperDrive left,right;
  int lp=phase(left.update(0,L,true)),rp=phase(right.update(0,R,true));
  left.record_commit(0); right.record_commit(0);
  int lc=0,rc=0,ld=0,rd=0; long gyro=0;
  for(int ms=1;ms<=duration;ms++) {
    ld+=tick(left,lp,ms*1000,L); rd+=tick(right,rp,ms*1000,R);
    if(ms%100!=0) continue;
    lc+=ld; rc+=rd;
    // Ideal gyro generated from nominal geometry, not a measured IMU.
    const long step=(rd-ld)*nm_per_step/100;
    gyro+=(bad ? -step : step);
    const auto e=sample(3+ms/100,300+ms,ld,rd,gyro,bad?-step:step);
    const bool ok=pose.observe(e,310+ms);
    if(bad && !ok){std::cout<<"rejected_opposite_gyro "<<ms<<"\n";return 0;}
    check(ok);
    ld=rd=0;
  }
  check(!bad);
  const auto& p=pose.state();
  check(p.quality==WheelPoseIntegrator::Quality::Valid);
  std::cout<<lc<<" "<<rc<<" "<<p.x_mm<<" "<<p.y_mm<<" "<<p.yaw_mrad<<"\n";
}
