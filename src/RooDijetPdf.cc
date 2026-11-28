//---------------------------------------------------------------------------
#include "RooFit.h"

#include "../interface/RooDijetPdf.h"
#include <cmath>

using namespace std;
using namespace RooFit;

ClassImp(RooDijetAbsPdf)
ClassImp(RooDijet1Pdf)
ClassImp(RooDijet2Pdf)
ClassImp(RooDijet3Pdf)
ClassImp(Roo3DijetAbsPdf)
ClassImp(Roo3Dijet1Pdf)
ClassImp(Roo3Dijet2Pdf)
ClassImp(Roo3Dijet3Pdf)
//---------------------------------------------------------------------------
Double_t RooDijet1Pdf::evaluate() const
{
  using namespace std;
  Double_t x=_x/_sqrts;
  return pow(1-x,_p1)*pow(x,_p2);
}

Double_t RooDijet2Pdf::evaluate() const
{
  using namespace std;
  Double_t x=_x/_sqrts;
  return exp(_p1*x)*pow(x,_p2);
}

Double_t RooDijet3Pdf::evaluate() const
{
  using namespace std;
  Double_t x=_x/_sqrts;
  //  return pow(1.0+x*_p1,_p2);
  //  return pow(x,_p1+_p2*log(x)*log(x));
  //  return pow(1-pow(x,1./3),_p1)*pow(x,_p2);
  //    return pow(x,_p1+_p2*log(x));
  //  return pow(1+x,_p1)*pow(x,_p2*log(x));
  //  return pow(1-x,_p1)*pow(1+x,_p2*x);
  //  return pow(1-x,_p1)*pow(x,_p2*log(x));
  //  return pow(1-x,_p1)*exp(_p2*x);
  //  return pow(x,_p1+_p2*log(x));
  return pow(1-x,_p1)*pow(x,_p2*log(x));



}


//---------------------------------------------------------------------------


//---------------------------------------------------------------------------
Double_t Roo3Dijet1Pdf::evaluate() const
{
  if (_sqrts <= 0.0) return 0.0;
  const Double_t z = _x/_sqrts;
  if (z <= 0.0) return 0.0;
  const Double_t logz = std::log(z);
  return std::exp(_p1*std::log1p(z) + _p2*logz + _p3*logz*logz);
}

Double_t Roo3Dijet2Pdf::evaluate() const
{
if (_sqrts <= 0.0) return 0.0;
const double x = _x / _sqrts;
if (x <= 0.0) return 0.0;

constexpr double x0 = 0.1;
return std::exp(_p1 * std::log(x / x0) + _p2 * (std::sqrt(x) - std::sqrt(x0)) + _p3 * (x - x0));
}

Double_t Roo3Dijet3Pdf::evaluate() const
{
  if (_sqrts <= 0.0) return 0.0;
  const Double_t z = _x/_sqrts;
  if (z <= 0.0 || z >= 1.0) return 0.0;
  const Double_t logz = std::log(z);
  return std::exp(_p1*std::log1p(-std::sqrt(z)) + _p2*logz + _p3*logz*logz);
}
